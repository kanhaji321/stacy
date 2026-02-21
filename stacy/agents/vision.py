"""
Vision agent — gives Stacy the ability to see the screen.

Uses maim to take a screenshot (active window or full screen), then sends
the image bytes to Gemini via a standard generateContent call (NOT the Live
WebSocket — zero 1008 risk). The result is returned as a plain text string
that flows back through the normal tool result pipeline.

Screenshots are saved to cfg.SCREENSHOTS_DIR (/tmp/stacy_screenshots/).
That directory is wiped clean on daemon start, so files here only exist
for the lifetime of the current process.
"""

import os
import subprocess
import time

from langchain_core.tools import tool

import config as cfg
from stacy.log import get_logger

log = get_logger("agents.vision")


def _take_screenshot() -> str:
    """
    Take a full-screen screenshot using maim and save it to SCREENSHOTS_DIR.

    Returns:
        Absolute path to the saved PNG file.

    Raises:
        RuntimeError if maim fails.
    """
    ts = int(time.time() * 1000)
    filename = f"stacy_shot_{ts}.png"
    path = os.path.join(cfg.SCREENSHOTS_DIR, filename)

    cmd = ["maim", path]
    log.debug("Taking screenshot: %s", path)
    t0 = time.monotonic()

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    elapsed_ms = (time.monotonic() - t0) * 1000

    if result.returncode != 0:
        err = result.stderr.strip() or "maim returned non-zero exit code"
        raise RuntimeError(f"Screenshot failed: {err}")

    if not os.path.exists(path):
        raise RuntimeError("Screenshot file was not created")

    size_kb = os.path.getsize(path) / 1024
    log.debug("Screenshot saved: %s (%.0f KB, %.0fms)", filename, size_kb, elapsed_ms)
    return path


def _call_vision_model(image_path: str, prompt: str) -> str:
    """
    Send image to Gemini generateContent (NOT the Live API) and return the text.

    Uses inline bytes — no File API upload, no cleanup needed beyond the
    screenshot file itself.
    """
    from google import genai
    from google.genai import types
    from dotenv import load_dotenv
    load_dotenv()

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise EnvironmentError("GEMINI_API_KEY not set")

    client = genai.Client(api_key=api_key)

    with open(image_path, "rb") as f:
        image_bytes = f.read()

    log.debug("Calling vision model (%s) with %d byte image", cfg.VISION_MODEL, len(image_bytes))
    t0 = time.monotonic()

    response = client.models.generate_content(
        model=cfg.VISION_MODEL,
        contents=[
            types.Part.from_bytes(data=image_bytes, mime_type="image/png"),
            types.Part.from_text(text=prompt),
        ],
    )

    elapsed_ms = (time.monotonic() - t0) * 1000
    result = response.text or ""
    log.debug("Vision model response: %.0fms, %d chars", elapsed_ms, len(result))
    return result.strip()


@tool
async def look_at_screen() -> str:
    """
    Take a screenshot and describe what is visible on the screen.
    Use this when the user asks what's on screen, wants you to look at something,
    or when context would help you understand what they're working on.
    """
    log.info("look_at_screen()")
    try:
        path = _take_screenshot()
        prompt = (
            "You are Stacy, a voice assistant with a sharp personality. "
            "Describe what you see on this screenshot naturally and concisely — "
            "like a real person glancing at a screen, not a technical image analysis. "
            "Focus on what the user is doing, what app is open, any notable content. "
            "Keep it short and conversational."
        )
        description = _call_vision_model(path, prompt)
        log.info("look_at_screen result: %d chars", len(description))
        return description
    except Exception as e:
        log.error("look_at_screen failed: %s", e)
        return f"Couldn't see the screen: {e}"


@tool
async def read_text_on_screen() -> str:
    """
    Take a screenshot and extract all readable text exactly as shown.
    Use this when the user asks you to read an error message, copy text from screen,
    or when precise text content matters (error logs, code, filenames, messages).
    """
    log.info("read_text_on_screen()")
    try:
        path = _take_screenshot()
        prompt = (
            "Extract ALL readable text from this screenshot exactly as shown. "
            "Preserve formatting, line breaks, and structure as much as possible. "
            "Include everything: error messages, code, filenames, UI labels, "
            "terminal output, menu text — nothing omitted. "
            "Output ONLY the extracted text, no commentary."
        )
        text = _call_vision_model(path, prompt)
        log.info("read_text_on_screen result: %d chars", len(text))
        return text
    except Exception as e:
        log.error("read_text_on_screen failed: %s", e)
        return f"Couldn't read the screen: {e}"


TOOLS = [look_at_screen, read_text_on_screen]
