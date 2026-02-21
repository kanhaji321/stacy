"""
Web Scraper Agent — fetch and extract data from web pages.

Tools:
  - scrape_page_text:     Get the main readable text from a URL
  - scrape_page_links:    Extract all links from a page
  - scrape_page_headings: Extract the heading structure (h1–h6)

Uses requests + BeautifulSoup (no headless browser needed).
"""

import asyncio

import requests
from bs4 import BeautifulSoup, Comment
from langchain_core.tools import tool

import config as cfg
from stacy.log import get_logger

log = get_logger("agents.web_scraper")

# ── Defaults ─────────────────────────────────────────────

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}

_TIMEOUT = 15  # seconds

# Tags to strip before extracting text (noise)
_STRIP_TAGS = {"script", "style", "nav", "footer", "header", "aside", "noscript", "svg", "form"}


# ── Helpers ──────────────────────────────────────────────

def _fetch(url: str) -> BeautifulSoup:
    """Fetch a URL and return a BeautifulSoup tree.
    Falls back to verify=False if SSL cert verification fails."""
    log.debug("Fetching: %s", url)
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=_TIMEOUT)
    except requests.exceptions.SSLError:
        log.warning("SSL verify failed for %s, retrying without verification", url)
        resp = requests.get(url, headers=_HEADERS, timeout=_TIMEOUT, verify=False)
    resp.raise_for_status()
    return BeautifulSoup(resp.text, "html.parser")


def _clean_soup(soup: BeautifulSoup) -> BeautifulSoup:
    """Remove noisy tags and comments from the soup for cleaner text extraction."""
    for tag in soup.find_all(_STRIP_TAGS):
        tag.decompose()
    for comment in soup.find_all(string=lambda t: isinstance(t, Comment)):
        comment.extract()
    return soup


def _truncate(text: str) -> str:
    """Truncate to stay within the safe Gemini result length."""
    if len(text) > cfg.TOOL_RESULT_MAX_LENGTH:
        text = text[: cfg.TOOL_RESULT_MAX_LENGTH] + "\n...(truncated)"
    return text


# ═════════════════════════════════════════════════════════
#  TOOLS
# ═════════════════════════════════════════════════════════

@tool
async def scrape_page_text(url: str) -> str:
    """Scrape a web page and return its main text content. Use when the user asks to 'read', 'get the content of', or 'scrape text from' a URL. Strips ads, navigation, and scripts. Returns clean readable text."""
    log.info("Scraping text from: %s", url)
    try:
        loop = asyncio.get_event_loop()
        soup = await loop.run_in_executor(None, _fetch, url)
        _clean_soup(soup)

        # Try to find the main content area first
        main = soup.find("main") or soup.find("article") or soup.find("body")
        if not main:
            return "Could not extract content from the page."

        # Get text, collapse whitespace, strip blank lines
        lines = main.get_text(separator="\n", strip=True).splitlines()
        text = "\n".join(line for line in lines if line.strip())

        if not text:
            return "Page returned no readable text content."

        log.info("Scraped %d chars from %s", len(text), url)
        return _truncate(text)

    except requests.exceptions.Timeout:
        log.error("Timeout scraping %s", url)
        return f"Timed out after {_TIMEOUT}s trying to reach {url}"
    except requests.exceptions.HTTPError as e:
        log.error("HTTP error scraping %s: %s", url, e)
        return f"HTTP error: {e}"
    except Exception as e:
        log.error("Scrape error for %s: %s", url, e)
        return f"Failed to scrape page: {e}"


@tool
async def scrape_page_links(url: str) -> str:
    """Extract all links from a web page. Use when the user asks to 'get links from', 'list links on', or 'find URLs on' a page. Returns a numbered list of link text and URLs."""
    log.info("Extracting links from: %s", url)
    try:
        loop = asyncio.get_event_loop()
        soup = await loop.run_in_executor(None, _fetch, url)

        links = []
        seen = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href or href.startswith("#") or href.startswith("javascript:"):
                continue
            # Make relative links absolute
            if href.startswith("/"):
                from urllib.parse import urlparse
                parsed = urlparse(url)
                href = f"{parsed.scheme}://{parsed.netloc}{href}"
            # Deduplicate
            if href in seen:
                continue
            seen.add(href)

            label = a.get_text(strip=True) or "(no text)"
            links.append(f"  {len(links) + 1}. {label}\n     {href}")

        if not links:
            return f"No links found on {url}"

        text = f"Found {len(links)} links on {url}:\n" + "\n".join(links)
        log.info("Found %d links on %s", len(links), url)
        return _truncate(text)

    except requests.exceptions.Timeout:
        log.error("Timeout fetching links from %s", url)
        return f"Timed out after {_TIMEOUT}s trying to reach {url}"
    except Exception as e:
        log.error("Link extraction error for %s: %s", url, e)
        return f"Failed to extract links: {e}"


@tool
async def scrape_page_headings(url: str) -> str:
    """Extract the heading structure (h1 through h6) from a web page. Use when the user asks for a 'page outline', 'heading structure', or 'table of contents' of a URL. Returns an indented hierarchy of headings."""
    log.info("Extracting headings from: %s", url)
    try:
        loop = asyncio.get_event_loop()
        soup = await loop.run_in_executor(None, _fetch, url)

        headings = []
        for tag in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
            level = int(tag.name[1])
            text = tag.get_text(strip=True)
            if text:
                indent = "  " * (level - 1)
                headings.append(f"{indent}{tag.name.upper()}: {text}")

        if not headings:
            return f"No headings found on {url}"

        text = f"Headings on {url}:\n" + "\n".join(headings)
        log.info("Found %d headings on %s", len(headings), url)
        return _truncate(text)

    except requests.exceptions.Timeout:
        log.error("Timeout fetching headings from %s", url)
        return f"Timed out after {_TIMEOUT}s trying to reach {url}"
    except Exception as e:
        log.error("Heading extraction error for %s: %s", url, e)
        return f"Failed to extract headings: {e}"


TOOLS = [scrape_page_text, scrape_page_links, scrape_page_headings]
