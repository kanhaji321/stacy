"""
Web Search Agent — search the web and return results directly.

Uses DuckDuckGo Search for:
  - Web search results (title, URL, snippet)
  - Website URL lookup (find the official site for an org/company)
  - Instant answers for quick facts

Does NOT open a browser. Results are returned as text for Stacy to read aloud.
"""

import asyncio
import urllib.parse

from ddgs import DDGS
from langchain_core.tools import tool

import config as cfg
from stacy.log import get_logger

log = get_logger("agents.web_search")


def _ddg_search(query: str, max_results: int = 5) -> list[dict]:
    """Search DuckDuckGo. Returns list of {title, href, body}."""
    log.debug("DDG search: '%s' (max=%d)", query, max_results)
    try:
        results = DDGS().text(query, max_results=max_results)
        return results or []
    except Exception as e:
        log.error("DDG search error: %s", e)
        return []


def _ddg_answers(query: str) -> str | None:
    """Try to get an instant answer from DuckDuckGo."""
    try:
        answers = DDGS().answers(query)
        if answers:
            return answers[0].get("text", "")
    except Exception:
        pass
    return None


# ═════════════════════════════════════════════════════════
#  TOOLS
# ═════════════════════════════════════════════════════════

@tool
async def search_web(query: str) -> str:
    """Search the web and return results directly WITHOUT opening a browser. Use this when the user asks a question, wants information, or asks you to 'search for' or 'look up' something. Returns titles, URLs, and snippets."""
    log.info("Web search: '%s'", query)
    try:
        # Run DDG in thread to not block async loop
        loop = asyncio.get_event_loop()

        # Try instant answer first
        instant = await loop.run_in_executor(None, _ddg_answers, query)

        # Get search results
        results = await loop.run_in_executor(None, _ddg_search, query, 5)

        parts = []

        if instant and len(instant) > 10:
            parts.append(f"Quick Answer: {instant}")
            log.info("Got instant answer for '%s'", query)

        if results:
            parts.append("Search Results:")
            for i, r in enumerate(results, 1):
                entry = f"  {i}. {r.get('title', 'No title')}"
                href = r.get("href", "")
                body = r.get("body", "")
                if href:
                    entry += f"\n     {href}"
                if body:
                    entry += f"\n     {body}"
                parts.append(entry)
        elif not instant:
            parts.append(f"No results found for '{query}'")

        text = "\n".join(parts)
        if len(text) > cfg.TOOL_RESULT_MAX_LENGTH:
            text = text[:cfg.TOOL_RESULT_MAX_LENGTH] + "\n...(truncated)"

        log.info("Search returned %d results", len(results))
        return text

    except Exception as e:
        log.error("Search error: %s", e)
        return f"Search failed: {e}"


@tool
async def find_website_url(name: str) -> str:
    """Find the official website URL of an organization, company, college, product, etc. Use this BEFORE opening a website when the user says 'open X's website' and you don't know the exact URL. Returns the most likely official URL."""
    log.info("Finding website URL for: '%s'", name)
    try:
        query = f"{name} official website"
        loop = asyncio.get_event_loop()
        results = await loop.run_in_executor(None, _ddg_search, query, 5)

        if not results:
            return f"Could not find website for '{name}'"

        # Score results to find the most likely official URL
        name_words = set(name.lower().split())

        scored = []
        for r in results:
            url = r.get("href", "")
            if not url:
                continue

            try:
                domain = urllib.parse.urlparse(url).netloc.lower()
            except Exception:
                domain = url.lower()

            score = 0

            # Name words in domain
            for word in name_words:
                if len(word) > 2 and word in domain:
                    score += 10

            # Official TLDs
            if any(domain.endswith(tld) for tld in ['.edu', '.ac.in', '.edu.in', '.gov', '.gov.in']):
                score += 5
            elif domain.endswith('.org'):
                score += 3

            # "Official" in title or body
            combined = (r.get("title", "") + " " + r.get("body", "")).lower()
            if 'official' in combined:
                score += 5

            # Penalize aggregators
            if any(s in domain for s in ['wikipedia', 'facebook', 'twitter', 'linkedin', 'youtube', 'reddit', 'quora', 'brainly']):
                score -= 10

            scored.append((score, r))

        scored.sort(key=lambda x: x[0], reverse=True)

        best = scored[0][1]
        log.info("Best URL for '%s': %s (title: %s)", name, best.get("href"), best.get("title"))

        lines = [f"Official website for {name}: {best.get('href', '?')}"]
        if len(scored) > 1:
            alts = [s[1].get("href", "") for s in scored[1:3] if s[0] > 0]
            if alts:
                lines.append("Also found: " + ", ".join(alts))

        return "\n".join(lines)

    except Exception as e:
        log.error("URL lookup error: %s", e)
        return f"Lookup failed: {e}"


TOOLS = [search_web, find_website_url]
