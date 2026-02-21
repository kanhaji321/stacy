"""
Shell agent — execute commands in floating kitty terminal.

Interactive mode (default): Opens a floating kitty window so the user can see
output, enter passwords, Ctrl+C, etc.

Headless mode: Runs silently and captures stdout/stderr for simple queries.
"""

import asyncio
import subprocess

from langchain_core.tools import tool

import config as cfg
from stacy.log import get_logger

log = get_logger("agents.shell")


@tool
async def execute_command(command: str, interactive: bool = True) -> str:
    """Execute a shell command. Set interactive=true (default) to open a visible kitty terminal window.
    Use interactive=false for simple commands that just return output without needing user input."""
    log.info("execute_command: '%s' (interactive=%s)", command, interactive)

    if interactive:
        return await _run_in_kitty(command)
    else:
        return await _run_headless(command)


async def _run_in_kitty(command: str) -> str:
    """Open a floating kitty terminal and execute the command there."""
    # Set BSPWM rule for floating window
    try:
        await asyncio.create_subprocess_exec(
            "bspc", "rule", "-a", cfg.KITTY_CLASS,
            "state=floating", "center=true", "rectangle=900x500+0+0",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        log.debug("BSPWM floating rule set for %s", cfg.KITTY_CLASS)
    except Exception as e:
        log.warning("Failed to set bspc rule: %s", e)

    # Wrap command to show exit status and wait for user
    wrapped = (
        f'{command}; '
        f'echo ""; echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"; '
        f'echo "Done (exit $status). Press Enter to close."; '
        f'read'
    )

    kitty_cmd = [
        "kitty",
        f"--class={cfg.KITTY_CLASS}",
        f"--title=Stacy: {command[:50]}",
        "-o", f"font_size={cfg.KITTY_FONT_SIZE}",
        "fish", "-c", wrapped,
    ]

    log.debug("Launching kitty: %s", " ".join(kitty_cmd[:6]))
    try:
        subprocess.Popen(
            kitty_cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        log.info("Kitty terminal launched for: %s", command[:80])
        return f"Command launched in terminal: {command}"
    except Exception as e:
        log.error("Kitty launch error: %s", e)
        return f"Failed to open terminal: {e}"


async def _run_headless(command: str) -> str:
    """Run command silently and capture output."""
    log.debug("Headless: %s", command[:100])
    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=cfg.COMMAND_TIMEOUT
        )
        output = stdout.decode().strip()
        errors = stderr.decode().strip()
        result = output if output else errors

        # Truncate to avoid 1008 on large tool results
        if len(result) > cfg.TOOL_RESULT_MAX_LENGTH:
            result = result[:cfg.TOOL_RESULT_MAX_LENGTH] + "\n...(truncated)"

        log.info("Headless result: %d chars, exit=%d", len(result), proc.returncode)
        return result or "(no output)"

    except asyncio.TimeoutError:
        log.warning("Headless command timed out: %s", command[:60])
        return f"Command timed out after {cfg.COMMAND_TIMEOUT}s"
    except Exception as e:
        log.error("Headless error: %s", e)
        return f"Error: {e}"


TOOLS = [execute_command]
