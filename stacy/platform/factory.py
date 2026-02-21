"""Factory for OS/WM drivers — auto-detects platform."""

from stacy.log import get_logger
from stacy.platform.arch_bspwm import ArchBSPWMDriver
from stacy.platform.interface import OSInterface

log = get_logger("platform.factory")

_driver: OSInterface | None = None


def get_driver() -> OSInterface:
    """Get the platform driver (singleton). Creates on first call."""
    global _driver
    if _driver is None:
        os_id = "arch"
        try:
            with open("/etc/os-release") as f:
                for line in f:
                    if line.startswith("ID="):
                        os_id = line.split("=", 1)[1].strip().strip('"').lower()
                        break
        except FileNotFoundError:
            pass

        log.info("Detected OS: %s — using ArchBSPWMDriver", os_id)
        _driver = ArchBSPWMDriver()
    return _driver
