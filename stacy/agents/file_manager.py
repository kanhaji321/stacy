"""File manager agent — find, move, copy, delete, read files."""

import asyncio
import os
import shutil

from langchain_core.tools import tool

from stacy.log import get_logger

log = get_logger("agents.files")

PROTECTED_PATHS = frozenset({
    "/", "/bin", "/boot", "/dev", "/etc", "/lib", "/lib64",
    "/proc", "/sbin", "/sys", "/usr", "/var",
})


def _safe_path(path: str) -> str | None:
    """Resolve path and reject protected system directories."""
    resolved = os.path.realpath(os.path.expanduser(path))
    if resolved in PROTECTED_PATHS:
        log.warning("Blocked operation on protected path: %s", resolved)
        return None
    return resolved


@tool
async def find_files(name: str, directory: str = "~") -> str:
    """Search for files by name pattern in a directory (max depth 5)."""
    search_dir = os.path.expanduser(directory)
    log.info("Searching for '%s' in %s", name, search_dir)
    try:
        proc = await asyncio.create_subprocess_exec(
            "find", search_dir, "-maxdepth", "5",
            "-iname", f"*{name}*", "-type", "f",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
        files = [f for f in stdout.decode().strip().split("\n") if f][:20]
        log.info("Found %d files matching '%s'", len(files), name)
        return "\n".join(files) if files else f"No files matching '{name}' found"
    except asyncio.TimeoutError:
        return "Search timed out"
    except Exception as e:
        log.error("Find error: %s", e)
        return f"Error: {e}"


@tool
async def move_file(source: str, destination: str) -> str:
    """Move a file or directory to a new location."""
    src = _safe_path(source)
    dst = _safe_path(destination)
    if not src:
        return f"Cannot move from protected path: {source}"
    if not dst:
        return f"Cannot move to protected path: {destination}"
    log.info("Moving %s → %s", src, dst)
    try:
        shutil.move(src, dst)
        return f"Moved {source} to {destination}"
    except Exception as e:
        log.error("Move error: %s", e)
        return f"Error: {e}"


@tool
async def copy_file(source: str, destination: str) -> str:
    """Copy a file or directory to a new location."""
    src = _safe_path(source)
    dst = _safe_path(destination)
    if not src:
        return f"Cannot copy from protected path: {source}"
    if not dst:
        return f"Cannot copy to protected path: {destination}"
    log.info("Copying %s → %s", src, dst)
    try:
        if os.path.isdir(src):
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
        return f"Copied {source} to {destination}"
    except Exception as e:
        log.error("Copy error: %s", e)
        return f"Error: {e}"


@tool
async def delete_file(path: str) -> str:
    """Delete a file. For safety, only deletes files and empty directories."""
    resolved = _safe_path(path)
    if not resolved:
        return f"Cannot delete protected path: {path}"
    log.info("Deleting: %s", resolved)
    try:
        if os.path.isfile(resolved):
            os.remove(resolved)
            return f"Deleted file: {path}"
        elif os.path.isdir(resolved):
            os.rmdir(resolved)  # Only empty directories
            return f"Deleted empty directory: {path}"
        else:
            return f"Not found: {path}"
    except OSError as e:
        log.error("Delete error: %s", e)
        return f"Error: {e}"


@tool
async def read_file_content(path: str) -> str:
    """Read the first 200 lines of a text file."""
    resolved = os.path.realpath(os.path.expanduser(path))
    log.info("Reading: %s", resolved)
    try:
        with open(resolved, "r", errors="replace") as f:
            lines = []
            for i, line in enumerate(f):
                if i >= 200:
                    lines.append("\n... (truncated at 200 lines)")
                    break
                lines.append(line)
        log.debug("Read %d lines from %s", len(lines), resolved)
        return "".join(lines)
    except Exception as e:
        log.error("Read error: %s", e)
        return f"Error reading {path}: {e}"


@tool
async def list_directory(path: str = ".") -> str:
    """List contents of a directory."""
    resolved = os.path.realpath(os.path.expanduser(path))
    log.info("Listing: %s", resolved)
    try:
        entries = sorted(os.listdir(resolved))
        result = []
        for entry in entries[:50]:
            full = os.path.join(resolved, entry)
            marker = "/" if os.path.isdir(full) else ""
            result.append(f"{entry}{marker}")
        if len(entries) > 50:
            result.append(f"... and {len(entries) - 50} more")
        return "\n".join(result)
    except Exception as e:
        log.error("List dir error: %s", e)
        return f"Error: {e}"


TOOLS = [find_files, move_file, copy_file, delete_file, read_file_content, list_directory]
