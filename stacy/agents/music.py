"""Music agent — search YouTube via DuckDuckGo and launch tuimp."""

import asyncio
import random
import subprocess

from ddgs import DDGS
from langchain_core.tools import tool

from stacy.log import get_logger

_HEADERS = [
    "Stacy's playing music — enjoy listening to",
    "Here you go — now playing",
    "Sit back and enjoy",
    "Your music is ready —",
    "Playing for you —",
    "Found it! Now playing",
    "Enjoy the vibes —",
    "On for you now —",
]

log = get_logger("agents.music")


def _kill_existing_player():
    """Kill any running tuimp instance."""
    try:
        subprocess.run(["pkill", "-f", "tuimp"], capture_output=True)
    except Exception:
        pass


@tool
async def play_music(query: str) -> str:
    """Play a song. Searches YouTube via DuckDuckGo, then launches tuimp in a floating window.
    IMPORTANT: This ends the voice session so Stacy doesn't listen to the music.
    Say goodbye to the user before calling this.
    """
    log.info("play_music: '%s'", query)
    try:
        # Search YouTube via DuckDuckGo
        search_query = f"site:youtube.com {query}"
        loop = asyncio.get_event_loop()
        results = await loop.run_in_executor(
            None, lambda: list(DDGS().text(search_query, max_results=5)))

        url = None
        title = query
        for r in results:
            href = r.get("href", "")
            if "youtube.com/watch?v=" in href or "youtu.be/" in href:
                url = href
                title = r.get("title", query).replace(" - YouTube", "")
                break

        if not url:
            log.warning("No YouTube video found for: %s", query)
            return f"Couldn't find a YouTube video for '{query}'"

        log.info("Found: '%s' → %s", title, url)

        # Kill existing player, launch tuimp
        _kill_existing_player()
        await asyncio.sleep(0.2)

        header = f"{random.choice(_HEADERS)} {title}"
        subprocess.Popen(
            [
                "kitty",
                "--title", "TUI Music Player",
                "--class", "tuimp-float",
                "--app-id", "tuimp-float",
                "-o", "remember_window_size=no",
                "-o", "initial_window_width=84c",
                "-o", "initial_window_height=22c",
                "tuimp",
                "-header", header,
                url,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

        log.info("Launched tuimp: %s", title)
        return "SESSION_END_REQUESTED"

    except Exception as e:
        log.error("play_music error: %s", e)
        return f"Error: {e}"


@tool
async def stop_music() -> str:
    """Stop the currently playing music by closing tuimp."""
    _kill_existing_player()
    return "Music stopped"


TOOLS = [play_music, stop_music]
