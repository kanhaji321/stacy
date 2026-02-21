"""Window manager agent — BSPWM window operations."""

import json

from langchain_core.tools import tool

from stacy.log import get_logger
from stacy.platform.factory import get_driver

log = get_logger("agents.wm")


@tool
async def window_close(window_id: str = "") -> str:
    """Close a window. Leave window_id empty to close the focused window."""
    log.info("Closing window: %s", window_id or "focused")
    return await get_driver().window_manage("close", window_id or None)


@tool
async def window_focus(direction: str) -> str:
    """Focus the window in a direction: left, right, up, or down."""
    action = f"focus_{direction.lower()}"
    log.info("Focus window: %s", action)
    return await get_driver().window_manage(action)


@tool
async def window_move_to_workspace(workspace: str, window_id: str = "") -> str:
    """Move a window to a specific workspace number or name."""
    log.info("Moving window '%s' → workspace %s", window_id or "focused", workspace)
    return await get_driver().move_window_to_workspace(window_id, workspace)


@tool
async def switch_workspace(workspace: str) -> str:
    """Switch to a specific workspace by name or number."""
    log.info("Switching to workspace: %s", workspace)
    return await get_driver().switch_workspace(workspace)


@tool
async def list_windows() -> str:
    """List all open windows with their IDs, names, and desktops."""
    log.info("Listing windows")
    windows = await get_driver().list_windows()
    if not windows:
        return "No windows found"
    return json.dumps(windows, indent=2)


TOOLS = [window_close, window_focus, window_move_to_workspace, switch_workspace, list_windows]
