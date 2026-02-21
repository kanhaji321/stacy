"""
ADB Agent — full Android device control via ADB shell.

Tested against actual device output. Uses proper quoting for content queries,
thefuzz for contact/app search, and covers: calls, SMS, contacts, notifications,
apps, device control (brightness, volume, DND, screen, WiFi), file access,
screenshots, and a raw command fallback.
"""

import asyncio
import datetime
import os
import re

from langchain_core.tools import tool

import config as cfg
from stacy.log import get_logger

log = get_logger("agents.adb")

ADB_TIMEOUT = 10


# ── ADB Runner ──────────────────────────────────────────

async def _adb(args: str, timeout: int = ADB_TIMEOUT) -> tuple[str, int]:
    """Run an adb command and return (stdout, returncode)."""
    cmd = f"adb {args}"
    log.debug("adb> %s", cmd[:120])
    try:
        proc = await asyncio.create_subprocess_shell(
            cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=timeout)
        out = stdout.decode(errors="replace").strip()
        err = stderr.decode(errors="replace").strip()
        if proc.returncode != 0 and err:
            log.warning("adb error (rc=%d): %s", proc.returncode, err[:200])
            out = out or err
        return out, proc.returncode
    except asyncio.TimeoutError:
        log.warning("adb timed out (%ds): %s", timeout, args[:80])
        return "Command timed out", 1
    except Exception as e:
        log.error("adb exception: %s", e)
        return f"Error: {e}", 1


async def _shell(cmd: str, timeout: int = ADB_TIMEOUT) -> str:
    """Shorthand: adb shell <cmd>, returns stdout."""
    out, _ = await _adb(f"shell {cmd}", timeout)
    return out


async def _check_device() -> str | None:
    """Return device serial if connected, else None."""
    out, _ = await _adb("devices")
    for line in out.split("\n"):
        if "\tdevice" in line:
            return line.split("\t")[0]
    return None


def _extract(line: str, field: str) -> str:
    """Extract field=value from adb content query row."""
    m = re.search(rf'{field}=([^,\n]+)', line)
    if m:
        val = m.group(1).strip()
        return "" if val == "NULL" else val
    return ""


def _fuzzy_match(lines: list[str], query: str, threshold: int = 60) -> list[str]:
    """Rank lines by similarity to query using Levenshtein distance (thefuzz).
    Returns lines scoring above threshold, sorted best-first."""
    if not lines:
        return []
    from thefuzz import fuzz
    scored = []
    q = query.lower()
    for line in lines:
        # Score against the first field (name before tab, or full line)
        compare = line.split("\t")[0] if "\t" in line else line
        score = max(
            fuzz.token_sort_ratio(q, compare.lower()),
            fuzz.partial_ratio(q, compare.lower()),
        )
        if score >= threshold:
            scored.append((score, line))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [line for _, line in scored]


def _no_device():
    return "No Android device connected via ADB"


# ══════════════════════════════════════════════════════════
#  TOOLS
# ══════════════════════════════════════════════════════════

# ── Device Info ──────────────────────────────────────────

@tool
async def adb_device_info() -> str:
    """Get Android device info: model, battery, storage, Android version, screen state, brightness, DND mode, current foreground app."""
    log.info("Getting device info")
    if not await _check_device():
        return _no_device()

    props = {
        "Model": "getprop ro.product.model",
        "Android": "getprop ro.build.version.release",
        "SDK": "getprop ro.build.version.sdk",
    }
    info = {}
    for k, cmd in props.items():
        info[k] = await _shell(cmd)

    # Battery
    batt = await _shell("dumpsys battery")
    for line in batt.split("\n"):
        line = line.strip()
        if line.startswith("level:"):
            info["Battery"] = line.split(":", 1)[1].strip() + "%"
        elif line.startswith("status:"):
            s = line.split(":", 1)[1].strip()
            info["Charging"] = {"2": "Yes", "5": "Full"}.get(s, "No")

    # Storage
    storage = await _shell("df -h /data | tail -1")
    if storage:
        parts = storage.split()
        if len(parts) >= 4:
            info["Storage"] = f"{parts[2]} free of {parts[1]}"

    # Screen
    power = await _shell("dumpsys power | grep mWakefulness")
    if "Awake" in power:
        info["Screen"] = "On"
    else:
        info["Screen"] = "Off"

    # Brightness
    info["Brightness"] = await _shell("settings get system screen_brightness")

    # DND
    zen = await _shell("settings get global zen_mode")
    info["DND"] = "On" if zen.strip() != "0" else "Off"

    # Foreground app
    focus = await _shell("dumpsys window | grep mCurrentFocus | head -1")
    m = re.search(r'(\S+)/(\S+)', focus)
    if m:
        info["Foreground App"] = m.group(1)

    lines = [f"  {k}: {v}" for k, v in info.items()]
    return "Android Device:\n" + "\n".join(lines)


# ── Contacts (fuzzy search) ─────────────────────────────

@tool
async def adb_search_contacts(name: str) -> str:
    """Search contacts on the Android device by name (fuzzy). Returns matching contacts with phone numbers."""
    log.info("Searching contacts for: '%s'", name)
    if not await _check_device():
        return _no_device()

    # Query all contacts with phone numbers — proper quoting for the where clause
    out, rc = await _adb(
        "shell content query --uri content://com.android.contacts/data"
        " --projection display_name:data1:mimetype"
        " --where \"mimetype=\\'vnd.android.cursor.item/phone_v2\\'\"",
        timeout=15,
    )

    if rc != 0 or "Error" in out:
        return f"Could not query contacts: {out[:300]}"

    # Parse into "Name\tPhone" lines
    all_contacts = []
    for line in out.split("\n"):
        dn = _extract(line, "display_name")
        phone = _extract(line, "data1")
        if dn and phone:
            all_contacts.append(f"{dn}\t{phone}")

    if not all_contacts:
        return "No contacts with phone numbers found on device"

    # Deduplicate
    all_contacts = list(dict.fromkeys(all_contacts))
    log.debug("Total contacts: %d, searching for '%s'", len(all_contacts), name)

    # Fuzzy search via thefuzz (Levenshtein distance)
    results = _fuzzy_match(all_contacts, name, threshold=55)

    if not results:
        return f"No contacts matching '{name}'"

    # Cap at 5 to keep response compact (avoids 1008 errors)
    # If multiple, Gemini can ask the user which one they meant
    matches = []
    for line in results[:5]:
        parts = line.split("\t", 1)
        if len(parts) == 2:
            matches.append(f"  {parts[0]}: {parts[1]}")

    log.info("Found %d contacts matching '%s' (showing %d)", len(results), name, len(matches))
    return f"Contacts matching '{name}':\n" + "\n".join(matches)


# ── Call Log ────────────────────────────────────────────

@tool
async def adb_get_call_log(count: int = 10) -> str:
    """Get recent call history from the Android device. Shows name, number, type (incoming/outgoing/missed), time, and duration."""
    log.info("Getting call log (count=%d)", count)
    if not await _check_device():
        return _no_device()

    limit = min(count, 30)
    out, rc = await _adb(
        "shell content query --uri content://call_log/calls"
        " --projection name:number:type:date:duration"
        f" --sort \"\\\"date DESC\\\"\" --limit {limit}",
        timeout=15,
    )

    if rc != 0 or not out or "Error" in out:
        return f"Could not access call log: {out[:300]}"

    TYPES = {"1": "Incoming", "2": "Outgoing", "3": "Missed",
             "4": "Voicemail", "5": "Rejected", "6": "Blocked"}

    entries = []
    for line in out.split("\n"):
        if "Row:" not in line:
            continue
        name = _extract(line, "name") or ""
        number = _extract(line, "number") or "?"
        ctype = TYPES.get(_extract(line, "type"), "Unknown")
        date_ms = _extract(line, "date")
        dur = _extract(line, "duration")

        time_str = ""
        if date_ms and date_ms.isdigit():
            dt = datetime.datetime.fromtimestamp(int(date_ms) / 1000)
            time_str = dt.strftime("%b %d, %H:%M")

        caller = name if name else number
        dur_str = f" ({dur}s)" if dur and dur.isdigit() and int(dur) > 0 else ""
        entries.append(f"  {ctype}: {caller} [{number}] — {time_str}{dur_str}")

    if not entries:
        return "No call history found"

    log.info("Retrieved %d call log entries", len(entries))
    return "Recent Calls:\n" + "\n".join(entries)


# ── Make Call ────────────────────────────────────────────

@tool
async def adb_make_call(phone_number: str) -> str:
    """Make a phone call to a number on the Android device. If you have a contact name instead of a number, search contacts first with adb_search_contacts to get the number."""
    log.info("Making call to: %s", phone_number)
    if not await _check_device():
        return _no_device()

    clean = re.sub(r'[^\d+*#]', '', phone_number)
    if len(clean) < 3:
        return f"Invalid phone number: {phone_number}"

    # Wake screen first
    await _shell("input keyevent KEYCODE_WAKEUP")

    encoded = clean.replace("#", "%23")
    out, rc = await _adb(
        f'shell am start -a android.intent.action.CALL -d "tel:{encoded}"')

    if rc == 0:
        log.info("Call initiated to %s", clean)
        return f"Calling {clean}..."
    return f"Failed to initiate call: {out[:200]}"


# ── SMS ──────────────────────────────────────────────────

@tool
async def adb_send_sms(phone_number: str, message: str) -> str:
    """Send SMS from Android device. Opens compose with message filled — user confirms on phone. Search contact first if you only have a name."""
    log.info("SMS to %s: '%s'", phone_number, message[:50])
    if not await _check_device():
        return _no_device()

    clean = re.sub(r'[^\d+*#]', '', phone_number)
    if len(clean) < 3:
        return f"Invalid phone number: {phone_number}"

    escaped = message.replace("'", "'\\''")
    out, rc = await _adb(
        f"shell am start -a android.intent.action.SENDTO"
        f" -d sms:{clean}"
        f" --es sms_body '{escaped}'"
        f" --ez exit_on_sent true"
    )

    if rc == 0:
        await _shell("input keyevent KEYCODE_WAKEUP")
        return f"SMS to {clean} composed. Please confirm on your phone."
    return f"Failed to open SMS: {out[:200]}"


@tool
async def adb_read_sms(count: int = 5) -> str:
    """Read recent SMS messages from the Android device's inbox."""
    log.info("Reading SMS inbox (count=%d)", count)
    if not await _check_device():
        return _no_device()

    limit = min(count, 20)
    out, rc = await _adb(
        "shell content query --uri content://sms/inbox"
        " --projection address:body:date"
        f" --sort \"\\\"date DESC\\\"\" --limit {limit}",
        timeout=15,
    )

    if rc != 0 or not out:
        return f"Could not read SMS: {out[:200]}"

    entries = []
    for line in out.split("\n"):
        if "Row:" not in line:
            continue
        addr = _extract(line, "address") or "?"
        body = _extract(line, "body") or ""
        date_ms = _extract(line, "date")

        time_str = ""
        if date_ms and date_ms.isdigit():
            dt = datetime.datetime.fromtimestamp(int(date_ms) / 1000)
            time_str = dt.strftime("%b %d, %H:%M")

        # Truncate long messages
        if len(body) > 150:
            body = body[:150] + "..."
        entries.append(f"  [{time_str}] {addr}: {body}")

    if not entries:
        return "No SMS messages found"

    return "Recent SMS:\n" + "\n".join(entries)


# ── Notifications ────────────────────────────────────────

@tool
async def adb_get_notifications() -> str:
    """Read current notifications from the Android device's notification bar. Shows app, title, and message text."""
    log.info("Getting notifications")
    if not await _check_device():
        return _no_device()

    # --noredact shows actual notification content instead of "String [length=N]"
    out = await _shell(
        "dumpsys notification --noredact", timeout=15)

    if not out:
        return "Could not access notifications"

    # Parse notification records — extract title and text pairs
    notifications = []
    current_pkg = ""
    current_title = ""
    current_text = ""

    for line in out.split("\n"):
        line = line.strip()

        # Package name from the notification key
        pkg_match = re.search(r'pkg=(\S+)', line)
        if pkg_match:
            current_pkg = pkg_match.group(1)

        # Title
        title_match = re.match(r'android\.title=String \((.+)\)', line)
        if title_match:
            current_title = title_match.group(1)

        # Text
        text_match = re.match(r'android\.text=String \((.+)\)', line)
        if text_match:
            current_text = text_match.group(1)

            # We have a complete notification
            if current_title:
                entry = f"  [{current_title}] {current_text}"
                if entry not in notifications:
                    notifications.append(entry)
                current_title = ""
                current_text = ""

    if not notifications:
        return "No notifications found"

    log.info("Retrieved %d notifications", len(notifications))
    result = notifications[:25]
    text = "Notifications:\n" + "\n".join(result)
    if len(notifications) > 25:
        text += f"\n  ... and {len(notifications) - 25} more"
    return text


# ── Open App (with fuzzy package search) ─────────────────

KNOWN_APPS = {
    "whatsapp": "com.whatsapp",
    "youtube": "com.google.android.youtube",
    "chrome": "com.android.chrome",
    "settings": "com.android.settings",
    "camera": "com.android.camera2",
    "phone": "com.android.dialer",
    "dialer": "com.android.dialer",
    "messages": "com.google.android.apps.messaging",
    "sms": "com.google.android.apps.messaging",
    "gmail": "com.google.android.gm",
    "maps": "com.google.android.apps.maps",
    "photos": "com.google.android.apps.photos",
    "instagram": "com.instagram.android",
    "telegram": "org.telegram.messenger",
    "spotify": "com.spotify.music",
    "twitter": "com.twitter.android",
    "x": "com.twitter.android",
    "facebook": "com.facebook.katana",
    "netflix": "com.netflix.mediaclient",
    "files": "com.google.android.documentsui",
    "calculator": "com.google.android.calculator",
    "clock": "com.google.android.deskclock",
    "calendar": "com.google.android.calendar",
    "contacts": "com.google.android.contacts",
    "play store": "com.android.vending",
    "gallery": "com.google.android.apps.photos",
    "notes": "com.google.android.keep",
    "keep": "com.google.android.keep",
}


@tool
async def adb_open_app(app_name: str) -> str:
    """Open an app on the Android device by name. Supports common names and fuzzy package search."""
    log.info("Opening app: %s", app_name)
    if not await _check_device():
        return _no_device()

    app_lower = app_name.lower().strip()
    package = KNOWN_APPS.get(app_lower)

    if not package:
        # Fuzzy search installed packages
        all_pkgs_raw, _ = await _adb("shell pm list packages")
        all_pkgs = [l.replace("package:", "").strip()
                    for l in all_pkgs_raw.split("\n") if l.strip()]
        results = _fuzzy_match(all_pkgs, app_lower, threshold=50)
        if results:
            package = results[0]
            log.debug("Fuzzy matched package: %s", package)

    if not package:
        return f"Could not find app '{app_name}'"

    await _shell("input keyevent KEYCODE_WAKEUP")
    out, rc = await _adb(
        f"shell monkey -p {package} -c android.intent.category.LAUNCHER 1")

    if rc == 0:
        log.info("Opened %s (%s)", app_name, package)
        return f"Opened {app_name}"
    return f"Failed to open {app_name}: {out[:200]}"


# ── Device Control ───────────────────────────────────────

@tool
async def adb_device_control(action: str, value: str = "") -> str:
    """Control the Android device. Actions:
    - screen_on / screen_off / screen_toggle — wake or sleep the screen
    - brightness <0-255> — set screen brightness
    - volume_up / volume_down / volume_mute — control media volume
    - dnd_on / dnd_off — toggle Do Not Disturb
    - wifi_on / wifi_off — toggle WiFi
    - bluetooth_on / bluetooth_off — toggle Bluetooth
    - expand_notifications — pull down notification shade
    - collapse_notifications — close notification shade
    - back / home / recents — navigation buttons
    - lock — lock the screen
    - type <text> — type text on the phone keyboard"""
    log.info("Device control: action=%s value=%s", action, value)
    if not await _check_device():
        return _no_device()

    a = action.lower().strip()
    v = value.strip()

    KEYEVENTS = {
        "screen_on": "KEYCODE_WAKEUP",
        "screen_off": "KEYCODE_SLEEP",
        "screen_toggle": "KEYCODE_POWER",
        "volume_up": "KEYCODE_VOLUME_UP",
        "volume_down": "KEYCODE_VOLUME_DOWN",
        "volume_mute": "KEYCODE_VOLUME_MUTE",
        "back": "KEYCODE_BACK",
        "home": "KEYCODE_HOME",
        "recents": "KEYCODE_APP_SWITCH",
        "lock": "KEYCODE_POWER",
    }

    if a in KEYEVENTS:
        await _shell(f"input keyevent {KEYEVENTS[a]}")
        return f"Done: {action}"

    elif a == "brightness" and v:
        val = max(0, min(255, int(v)))
        await _shell(f"settings put system screen_brightness {val}")
        return f"Brightness set to {val}/255"

    elif a == "dnd_on":
        await _shell("settings put global zen_mode 1")
        return "Do Not Disturb: ON"

    elif a == "dnd_off":
        await _shell("settings put global zen_mode 0")
        return "Do Not Disturb: OFF"

    elif a == "wifi_on":
        await _shell("svc wifi enable")
        return "WiFi: ON"

    elif a == "wifi_off":
        await _shell("svc wifi disable")
        return "WiFi: OFF"

    elif a == "bluetooth_on":
        await _shell("svc bluetooth enable")
        return "Bluetooth: ON"

    elif a == "bluetooth_off":
        await _shell("svc bluetooth disable")
        return "Bluetooth: OFF"

    elif a == "expand_notifications":
        await _shell("cmd statusbar expand-notifications")
        return "Notification shade expanded"

    elif a == "collapse_notifications":
        await _shell("cmd statusbar collapse")
        return "Notification shade collapsed"

    elif a == "type" and v:
        # Escape for adb input text
        escaped = v.replace(" ", "%s").replace("'", "\\'")
        await _shell(f"input text '{escaped}'")
        return f"Typed: {v}"

    else:
        return f"Unknown action: {action}. Supported: screen_on, screen_off, brightness, volume_up, volume_down, dnd_on, dnd_off, wifi_on, wifi_off, bluetooth_on, bluetooth_off, back, home, recents, lock, expand_notifications, collapse_notifications, type"


# ── Screenshot ───────────────────────────────────────────

@tool
async def adb_screenshot() -> str:
    """Take a screenshot on the Android device and save it to ~/Pictures/."""
    log.info("Taking screenshot")
    if not await _check_device():
        return _no_device()

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    remote = f"/sdcard/screenshot_{ts}.png"
    local = os.path.expanduser(f"~/Pictures/android_screenshot_{ts}.png")

    out, rc = await _adb(f"shell screencap -p {remote}")
    if rc != 0:
        return f"Failed to capture: {out[:200]}"

    out, rc = await _adb(f"pull {remote} {local}")
    if rc != 0:
        return f"Failed to pull: {out[:200]}"

    await _adb(f"shell rm {remote}")
    log.info("Screenshot saved: %s", local)
    return f"Screenshot saved to {local}"


# ── Phone File Access ────────────────────────────────────

@tool
async def adb_file_list(path: str = "/sdcard") -> str:
    """List files and folders on the Android device. Default path is /sdcard (internal storage root)."""
    log.info("Listing files: %s", path)
    if not await _check_device():
        return _no_device()

    out = await _shell(f"ls -la {path} | head -40")
    if not out:
        return f"Path not found or empty: {path}"
    return f"Files in {path}:\n{out}"


@tool
async def adb_file_pull(remote_path: str, local_path: str = "") -> str:
    """Pull (download) a file from the Android device to the local machine."""
    log.info("Pulling: %s", remote_path)
    if not await _check_device():
        return _no_device()

    if not local_path:
        local_path = os.path.expanduser(
            f"~/Downloads/{os.path.basename(remote_path)}")

    out, rc = await _adb(f"pull {remote_path} {local_path}", timeout=30)
    if rc == 0:
        return f"Pulled {remote_path} → {local_path}"
    return f"Failed: {out[:200]}"


@tool
async def adb_file_push(local_path: str, remote_path: str = "/sdcard/") -> str:
    """Push (upload) a file from the local machine to the Android device."""
    log.info("Pushing: %s → %s", local_path, remote_path)
    if not await _check_device():
        return _no_device()

    local_path = os.path.expanduser(local_path)
    if not os.path.exists(local_path):
        return f"Local file not found: {local_path}"

    out, rc = await _adb(f"push {local_path} {remote_path}", timeout=60)
    if rc == 0:
        return f"Pushed {local_path} → {remote_path}"
    return f"Failed: {out[:200]}"


# ── Wireless ADB Connect ─────────────────────────────────

async def _get_all_devices() -> list[tuple[str, str]]:
    """Return list of (serial, model) for all connected USB devices."""
    out, _ = await _adb("devices -l")
    devices = []
    for line in out.split("\n"):
        if "\tdevice" not in line and "device " not in line:
            continue
        if line.strip().startswith("List"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial = parts[0]
        # Skip already-wireless connections (ip:port format)
        if re.match(r'\d+\.\d+\.\d+\.\d+:\d+', serial):
            continue
        # Extract model from "model:Pixel_7" if present
        model = ""
        for p in parts:
            if p.startswith("model:"):
                model = p.split(":", 1)[1].replace("_", " ")
                break
        devices.append((serial, model))
    return devices


@tool
async def adb_connect_wireless(device_serial: str = "") -> str:
    """Connect the Android device wirelessly over WiFi via ADB.
    Steps: 1) Get device IP from wlan interface via 'adb shell ip route',
    2) Restart ADB in TCP/IP mode on port 5555,
    3) Connect to the device wirelessly.
    The device must already be connected via USB for the initial setup.
    If multiple devices are connected, pass device_serial to pick one.
    If you don't know which device, call with no args — it will list them."""
    log.info("Starting wireless ADB connection (serial=%s)", device_serial or "auto")

    devices = await _get_all_devices()
    if not devices:
        return _no_device()

    # If multiple USB devices and no serial specified, ask the user
    if len(devices) > 1 and not device_serial:
        lines = [f"  {serial} — {model or 'unknown model'}" for serial, model in devices]
        log.info("Multiple devices found (%d), requesting disambiguation", len(devices))
        return ("Multiple devices connected:\n"
                + "\n".join(lines)
                + "\nWhich device should I connect wirelessly? "
                  "Tell me the name or serial and I'll proceed.")

    # Determine which serial to use
    if device_serial:
        # Validate the provided serial exists
        valid_serials = [s for s, _ in devices]
        if device_serial not in valid_serials:
            # Try fuzzy match on model name
            from thefuzz import fuzz
            best_score, best_serial = 0, ""
            for serial, model in devices:
                score = max(
                    fuzz.partial_ratio(device_serial.lower(), serial.lower()),
                    fuzz.partial_ratio(device_serial.lower(), model.lower()),
                )
                if score > best_score:
                    best_score, best_serial = score, serial
            if best_score >= 60 and best_serial:
                device_serial = best_serial
                log.debug("Fuzzy matched serial: %s (score=%d)", device_serial, best_score)
            else:
                return f"Device '{device_serial}' not found. Connected: {', '.join(valid_serials)}"
        serial_flag = f"-s {device_serial} "
    else:
        device_serial = devices[0][0]
        serial_flag = f"-s {device_serial} "

    log.info("Connecting device %s wirelessly", device_serial)

    # Step 1: Get the WiFi IP address from ip route
    route_out, _ = await _adb(f"{serial_flag}shell ip route")
    if not route_out:
        return "Could not get IP route info from device"

    log.debug("ip route output:\n%s", route_out)

    # Parse for wlan interface IP (wlan0, wlan1, wlan2, etc.)
    wlan_ip = None
    for line in route_out.strip().split("\n"):
        if re.search(r'\bwlan\d+\b', line):
            m = re.search(r'src\s+([\d.]+)', line)
            if m:
                wlan_ip = m.group(1)
                break

    if not wlan_ip:
        return ("Could not find WiFi IP address on the device. "
                "Make sure the device is connected to a WiFi network.")

    log.info("Found device WiFi IP: %s", wlan_ip)

    # Step 2: Switch ADB to TCP/IP mode on port 5555
    tcpip_out, rc = await _adb(f"{serial_flag}tcpip 5555", timeout=15)
    if rc != 0:
        return f"Failed to switch ADB to TCP/IP mode: {tcpip_out}"

    log.info("ADB switched to TCP/IP mode on port 5555")

    # Give the device a moment to restart adbd in TCP mode
    await asyncio.sleep(2)

    # Step 3: Connect wirelessly
    connect_out, rc = await _adb(f"connect {wlan_ip}:5555", timeout=15)

    if rc == 0 and "connected" in connect_out.lower():
        log.info("Wireless ADB connected to %s:5555", wlan_ip)
        return (f"Device connected wirelessly at {wlan_ip}:5555. "
                f"You can now unplug the USB cable.")

    return f"Failed to connect wirelessly: {connect_out}"


# ── Raw ADB Command ─────────────────────────────────────

@tool
async def adb_command(command: str) -> str:
    """Execute a raw ADB command on the connected Android device. Automatically prepends 'shell' if needed. Use for anything not covered by other ADB tools."""
    log.info("Raw ADB: %s", command[:100])
    if not await _check_device():
        return _no_device()

    # Auto-prepend 'shell' for plain commands
    ADB_SUBCOMMANDS = (
        "shell ", "push ", "pull ", "install ", "uninstall ",
        "logcat ", "forward ", "reverse ", "devices", "bugreport",
    )
    if not any(command.startswith(p) for p in ADB_SUBCOMMANDS):
        command = f"shell {command}"

    out, rc = await _adb(command, timeout=15)

    if len(out) > cfg.TOOL_RESULT_MAX_LENGTH:
        out = out[:cfg.TOOL_RESULT_MAX_LENGTH] + "\n...(truncated)"

    return out or "(no output)"


# ── Tool Registry ────────────────────────────────────────

TOOLS = [
    adb_device_info,
    adb_search_contacts,
    adb_get_call_log,
    adb_make_call,
    adb_send_sms,
    adb_read_sms,
    adb_get_notifications,
    adb_open_app,
    adb_device_control,
    adb_screenshot,
    adb_file_list,
    adb_file_pull,
    adb_file_push,
    adb_connect_wireless,
    adb_command,
]
