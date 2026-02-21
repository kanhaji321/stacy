"""
Agent tool registry — auto-discovers and registers all tools.

Usage:
    tools, gemini_decls = get_all_tools()
    register_tools(tools)
"""

from stacy.log import get_logger

log = get_logger("agents")


def _discover_tools() -> list:
    """Import all agent modules and collect their TOOLS lists."""
    from stacy.agents import browser, file_manager, music, shell, system, window_manager, adb, web_search, web_scraper, vision
    from stacy.agents.graph import get_session_tools

    all_tools = []
    all_tools.extend(browser.TOOLS)
    all_tools.extend(web_search.TOOLS)
    all_tools.extend(file_manager.TOOLS)
    all_tools.extend(music.TOOLS)
    all_tools.extend(shell.TOOLS)
    all_tools.extend(system.TOOLS)
    all_tools.extend(window_manager.TOOLS)
    all_tools.extend(adb.TOOLS)
    all_tools.extend(web_scraper.TOOLS)
    all_tools.extend(vision.TOOLS)
    all_tools.extend(get_session_tools())

    log.info("Discovered %d tools across %d agent modules",
             len(all_tools), 11)  # 10 agent modules + session tools
    return all_tools


def get_all_tools():
    """
    Returns all tools and registers them in the graph executor.

    Returns: (tools_list, gemini_declarations)
    """
    from stacy.agents.graph import register_tools, get_gemini_declarations

    tools = _discover_tools()
    register_tools(tools)
    declarations = get_gemini_declarations()
    return tools, declarations
