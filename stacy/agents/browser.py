"""Browser agent — open websites in the browser."""

import subprocess
import urllib.parse

from langchain_core.tools import tool

from stacy.log import get_logger

log = get_logger("agents.browser")

SITE_SHORTCUTS = {
    "leetcode": "https://leetcode.com",
    "github": "https://github.com",
    "youtube": "https://youtube.com",
    "google": "https://google.com",
    "chatgpt": "https://chat.openai.com",
    "reddit": "https://reddit.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "wikipedia": "https://wikipedia.org",
    "stackoverflow": "https://stackoverflow.com",
    "gmail": "https://mail.google.com",
    "drive": "https://drive.google.com",
    "maps": "https://maps.google.com",
    "netflix": "https://netflix.com",
    "spotify": "https://open.spotify.com",
    "whatsapp": "https://web.whatsapp.com",
}


def _resolve_url(site: str) -> str | None:
    """Resolve a site name/shortcut to a full URL. Returns None if ambiguous."""
    lower = site.lower().strip()
    # Exact shortcut match
    if lower in SITE_SHORTCUTS:
        return SITE_SHORTCUTS[lower]
    # Already a URL
    if site.startswith("http://") or site.startswith("https://"):
        return site
    # Looks like a domain (has a dot and a known TLD pattern)
    if "." in site and not " " in site:
        return f"https://{site}"
    # Ambiguous — can't resolve
    return None


def _get_browser() -> str:
    """Detect the best available browser."""
    preferred = ["thorium-browser", "firefox", "chromium", "google-chrome-stable"]
    for browser in preferred:
        result = subprocess.run(["which", browser], capture_output=True, text=True)
        if result.returncode == 0:
            log.debug("Detected browser: %s", browser)
            return browser
    log.debug("No preferred browser found, falling back to xdg-open")
    return "xdg-open"


@tool
async def open_website(url: str) -> str:
    """Open a URL in the browser. Use this ONLY when you already have the exact URL to open. If the user asks to open an org's or company's website and you don't know the URL, call find_website_url first to get it, then call this with the returned URL. Supports shortcuts: youtube, github, leetcode, gmail, etc."""
    resolved = _resolve_url(url)
    if not resolved:
        # Not a known shortcut and not a clear URL — fallback to .com guess
        resolved = f"https://{url.lower().strip().replace(' ', '')}.com"
    browser = _get_browser()
    log.info("Opening %s in %s (input: '%s')", resolved, browser, url)
    subprocess.Popen(
        [browser, resolved],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return f"Opened {resolved}"


@tool
async def open_search_in_browser(query: str) -> str:
    """Open a Google search in the browser. Use ONLY when the user explicitly says 'google this', 'search this in browser', or wants to browse search results visually. For normal questions, use search_web instead."""
    url = f"https://www.google.com/search?q={urllib.parse.quote(query)}"
    browser = _get_browser()
    log.info("Browser search: '%s' → %s", query, browser)
    subprocess.Popen(
        [browser, url],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return f"Opened search for: {query}"


TOOLS = [open_website, open_search_in_browser]
