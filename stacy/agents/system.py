"""System agent — diagnostics, application listing, and power management."""

import asyncio
import os

from langchain_core.tools import tool

from stacy.log import get_logger

log = get_logger("agents.system")


@tool
async def system_diagnostics() -> str:
    """Get system resource usage: CPU load averages, memory usage, etc."""
    log.info("Running system diagnostics")
    try:
        from stacy.platform.factory import get_driver
        stats = await get_driver().get_system_stats()
        lines = [f"  {k}: {v}" for k, v in stats.items()]
        return "System Stats:\n" + "\n".join(lines)
    except Exception as e:
        log.error("Diagnostics error: %s", e)
        return f"Error getting system stats: {e}"


@tool
async def list_installed_applications(category: str = "") -> str:
    """List installed GUI applications, optionally filtered by category name."""
    log.info("Listing applications (category='%s')", category or "all")
    apps = []
    desktop_dirs = [
        "/usr/share/applications",
        os.path.expanduser("~/.local/share/applications"),
    ]
    for d in desktop_dirs:
        if not os.path.isdir(d):
            continue
        for fname in os.listdir(d):
            if not fname.endswith(".desktop"):
                continue
            try:
                filepath = os.path.join(d, fname)
                name = exe = cats = ""
                with open(filepath, "r", errors="replace") as f:
                    for line in f:
                        if line.startswith("Name=") and not name:
                            name = line.split("=", 1)[1].strip()
                        elif line.startswith("Exec="):
                            exe = line.split("=", 1)[1].strip().split()[0]
                        elif line.startswith("Categories="):
                            cats = line.split("=", 1)[1].strip()
                if name and exe:
                    if category and category.lower() not in cats.lower():
                        continue
                    apps.append(f"{name} ({exe})")
            except Exception:
                continue

    apps = sorted(set(apps))
    log.info("Found %d applications", len(apps))
    if len(apps) > 50:
        apps = apps[:50] + ["... and more"]
    return "\n".join(apps) if apps else "No applications found"


@tool
async def system_suspend(action: str = "suspend") -> str:
    """Put the system to sleep/suspend/hibernate or shut it down, and end the Stacy session.
    Actions: suspend (default), hibernate, poweroff, reboot.
    Use when user says 'put my system to sleep', 'suspend', 'hibernate', 'shut down', 'restart', etc."""
    log.info("System power action: %s", action)

    a = action.lower().strip()
    ACTIONS = {
        "suspend": "systemctl suspend",
        "sleep": "systemctl suspend",
        "hibernate": "systemctl hibernate",
        "poweroff": "systemctl poweroff",
        "shutdown": "systemctl poweroff",
        "reboot": "systemctl reboot",
        "restart": "systemctl reboot",
    }

    cmd = ACTIONS.get(a)
    if not cmd:
        return f"Unknown power action: {action}. Use: suspend, hibernate, poweroff, or reboot."

    # Fire off the power command in a detached subprocess FIRST,
    # with a small delay so the session has time to clean up.
    # We use a shell wrapper: sleep 1.5 then execute, so it survives
    # the session teardown and asyncio loop shutdown.
    import subprocess
    subprocess.Popen(
        f"sleep 1.5 && {cmd}",
        shell=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    log.info("Scheduled '%s' in 1.5s (detached)", cmd)

    # Now end the Stacy session
    try:
        from stacy.agents.graph import _end_session_callback
        if _end_session_callback:
            await _end_session_callback(f"system {a}")
            log.info("Session ended before %s", a)
    except Exception as e:
        log.warning("Could not end session before %s: %s", a, e)

    return f"System {a} will execute in ~1s. SESSION_END_REQUESTED"


TOOLS = [system_diagnostics, list_installed_applications, system_suspend]
