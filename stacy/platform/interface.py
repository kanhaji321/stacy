"""Abstract interface for OS/WM operations."""

from abc import ABC, abstractmethod


class OSInterface(ABC):
    """Platform abstraction — implement for each OS/WM combination."""

    @abstractmethod
    async def window_manage(self, action: str, target: str = None) -> str:
        """Execute a window management action (close, focus, fullscreen, etc.)."""
        ...

    @abstractmethod
    async def get_system_stats(self) -> dict:
        """Get system resource stats (CPU load, memory, etc.)."""
        ...

    @abstractmethod
    async def list_windows(self) -> list[dict]:
        """List all open windows with id, name, desktop."""
        ...

    @abstractmethod
    async def switch_workspace(self, workspace: str) -> str:
        """Switch to a workspace by name/number."""
        ...

    @abstractmethod
    async def move_window_to_workspace(self, window_id: str, workspace: str) -> str:
        """Move a window to a specific workspace."""
        ...
