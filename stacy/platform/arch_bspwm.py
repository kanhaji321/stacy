"""
Arch Linux + BSPWM driver.

All window management via bspc, system stats from /proc.
"""

import asyncio

from stacy.log import get_logger
from stacy.platform.interface import OSInterface

log = get_logger("platform.bspwm")


class ArchBSPWMDriver(OSInterface):
    """Concrete driver for Arch Linux with BSPWM window manager."""

    _ACTIONS = {
        "close":       "bspc node -c",
        "kill":        "bspc node -k",
        "minimize":    "bspc node -g hidden=on",
        "fullscreen":  "bspc node -t fullscreen",
        "floating":    "bspc node -t floating",
        "tiled":       "bspc node -t tiled",
        "focus_left":  "bspc node -f west",
        "focus_right": "bspc node -f east",
        "focus_up":    "bspc node -f north",
        "focus_down":  "bspc node -f south",
    }

    async def window_manage(self, action: str, target: str = None) -> str:
        action_lower = action.lower().replace(" ", "_")
        cmd = self._ACTIONS.get(action_lower)
        if not cmd:
            available = ", ".join(self._ACTIONS.keys())
            log.warning("Unknown WM action: %s (available: %s)", action, available)
            return f"Unknown action: {action}. Available: {available}"

        if target:
            cmd += f" {target}"

        log.info("WM action: %s → %s", action, cmd)
        result = await self._run(cmd)
        return result or f"Done: {action}"

    async def get_system_stats(self) -> dict:
        log.debug("Reading system stats from /proc")
        stats = {}
        try:
            with open("/proc/loadavg") as f:
                parts = f.read().split()
                stats["load_1m"] = parts[0]
                stats["load_5m"] = parts[1]
                stats["load_15m"] = parts[2]

            with open("/proc/meminfo") as f:
                mem = {}
                for line in f:
                    if ":" in line:
                        key, val = line.split(":", 1)
                        mem[key.strip()] = int(val.strip().split()[0])
                total = mem.get("MemTotal", 1)
                avail = mem.get("MemAvailable", 0)
                used = total - avail
                stats["mem_total_gb"] = f"{total / 1048576:.1f}"
                stats["mem_used_gb"] = f"{used / 1048576:.1f}"
                stats["mem_percent"] = f"{used / total * 100:.1f}%"

            log.debug("System stats: %s", stats)
        except Exception as e:
            log.error("Failed to read system stats: %s", e)
            stats["error"] = str(e)
        return stats

    async def list_windows(self) -> list[dict]:
        log.debug("Listing BSPWM windows")
        windows = []
        try:
            result = await self._run("bspc query -N -n .window")
            if not result:
                return windows

            for wid in result.strip().split("\n"):
                wid = wid.strip()
                if not wid:
                    continue

                # Get window name via xprop
                name_raw = await self._run(
                    f"xprop -id {wid} _NET_WM_NAME | grep -oP '\".*?\"' | head -1"
                )
                name = name_raw.strip().strip('"') if name_raw else "Unknown"

                # Get desktop name
                desktop = await self._run(f"bspc query -D -n {wid} --names")
                desktop = desktop.strip() if desktop else "?"

                windows.append({"id": wid, "name": name, "desktop": desktop})

            log.info("Found %d windows", len(windows))
        except Exception as e:
            log.error("Failed to list windows: %s", e)
        return windows

    async def switch_workspace(self, workspace: str) -> str:
        log.info("Switching to workspace: %s", workspace)
        result = await self._run(f"bspc desktop -f {workspace}")
        return result or f"Switched to workspace {workspace}"

    async def move_window_to_workspace(self, window_id: str, workspace: str) -> str:
        wid = window_id or "focused"
        cmd = f"bspc node {wid} -d {workspace}"
        log.info("Moving window %s → workspace %s", wid, workspace)
        result = await self._run(cmd)
        return result or f"Moved window to workspace {workspace}"

    async def _run(self, cmd: str) -> str:
        """Run a shell command and return stdout."""
        try:
            proc = await asyncio.create_subprocess_shell(
                cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            output = stdout.decode().strip()
            err = stderr.decode().strip()
            if err:
                log.debug("Command stderr (%s): %s", cmd[:40], err[:200])
            return output
        except Exception as e:
            log.error("Command failed (%s): %s", cmd[:60], e)
            return f"Error: {e}"
