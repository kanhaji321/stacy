"""
LangGraph-based tool executor with planner-first routing.

Architecture:
    1. Tools defined with @tool (langchain_core) in each agent module
    2. Registered here via register_tools()
    3. Converted to Gemini function_declarations via get_gemini_declarations()
    4. Planner builds ordered multi-step tool plan
    5. Plan executes via LangGraph state executor
"""

from typing import TypedDict
import re
import time

from langgraph.graph import StateGraph, END
from langchain_core.tools import tool

import config as cfg
from stacy.log import get_logger

log = get_logger("agents.graph")


# ── Refusal mode (backend-enforced) ───────────────────────

_refusal_active = False

# Tools that are ALWAYS allowed even in refusal mode
_REFUSAL_EXEMPT = {"set_refusal_mode", "end_session"}


def is_refusal_active() -> bool:
    return _refusal_active


@tool
async def set_refusal_mode(active: bool) -> str:
    """Activate or deactivate refusal mode. Call with active=true when the user has crossed the abuse threshold (3+ direct insults aimed at you). Call with active=false when the user gives a genuine sincere apology. This blocks ALL tool execution at the backend level."""
    global _refusal_active
    prev = _refusal_active
    _refusal_active = active
    if active and not prev:
        log.warning("Refusal mode ACTIVATED by model — all tools blocked")
    elif not active and prev:
        log.info("Refusal mode DEACTIVATED by model — tools unblocked")
    else:
        log.debug("Refusal mode unchanged (active=%s)", active)
    return f"Refusal mode {'activated' if active else 'deactivated'}. {'No tools will execute until you deactivate it.' if active else 'Tools are available again.'}"


# ── Session control tool ─────────────────────────────────

_end_session_callback = None


def set_end_session_callback(callback):
    """Register async callback invoked when Gemini calls end_session."""
    global _end_session_callback
    _end_session_callback = callback
    log.debug("end_session callback registered")


@tool
async def end_session(reason: str = "user requested") -> str:
    """End the current conversation session. Call when user says goodbye, 'that's all', or similar farewell."""
    log.info("end_session tool called: %s", reason)
    if _end_session_callback:
        await _end_session_callback(reason)
    return "Session ended."


def get_session_tools():
    """Return session-management + refusal-mode tools."""
    return [end_session, set_refusal_mode]


# ── LangGraph State ──────────────────────────────────────

class ToolState(TypedDict):
    tool_name: str
    tool_args: dict
    result: str | None
    error: str | None


# ── Tool Registry ────────────────────────────────────────

_tools_by_name: dict = {}
_all_tools: list = []
_tool_to_agent: dict[str, str] = {}


def register_tools(tools: list):
    """Register LangChain tools for the executor."""
    global _all_tools
    _all_tools = tools
    _tools_by_name.clear()
    _tool_to_agent.clear()
    for t in tools:
        _tools_by_name[t.name] = t
        module = getattr(t, "__module__", "")
        if module.startswith("stacy.agents."):
            agent_name = module.rsplit(".", 1)[-1]
        else:
            agent_name = "session"
        _tool_to_agent[t.name] = agent_name
        log.debug("  Registered: %-30s (args=%s)", t.name,
                  list(t.args_schema.model_json_schema().get('properties', {}).keys())
                  if t.args_schema else "none")
    log.debug("Registered %d tools", len(_tools_by_name))


def get_gemini_declarations() -> list[dict]:
    """Convert registered LangChain tools to Gemini function_declarations format."""
    declarations = []
    for t in _all_tools:
        schema = t.args_schema.model_json_schema() if t.args_schema else {}
        props = {}
        required = []

        if schema:
            raw_props = schema.get("properties", {})
            for pname, pdef in raw_props.items():
                # Clean up Pydantic schema artifacts
                clean = {k: v for k, v in pdef.items() if k not in ("title",)}
                # Handle Optional[X] → anyOf: [{type: X}, {type: null}]
                if "anyOf" in clean:
                    types = [t.get("type") for t in clean["anyOf"] if "type" in t and t["type"] != "null"]
                    clean = {"type": types[0] if types else "string"}
                # Remove defaults (Gemini doesn't need them)
                clean.pop("default", None)
                props[pname] = clean
            required = schema.get("required", [])

        decl = {
            "name": t.name,
            "description": t.description or "",
        }
        if props:
            decl["parameters"] = {
                "type": "object",
                "properties": props,
                "required": required,
            }
        # Mark these tools as NON_BLOCKING so the model doesn't try to
        # narrate the call while invoking it — that causes a 1008 crash
        # because the server can't handle audio output and a tool call
        # in the same generation turn.
        if t.name in {"look_at_screen", "read_text_on_screen", "end_session"}:
            decl["behavior"] = "NON_BLOCKING"
        declarations.append(decl)

    log.debug("Generated %d Gemini function declarations", len(declarations))
    return [{"function_declarations": declarations}]


# ── LangGraph Executor ───────────────────────────────────

async def _execute_node(state: ToolState) -> dict:
    """Execute a single tool call via LangChain tool.ainvoke()."""
    name = state["tool_name"]
    args = state["tool_args"]

    tool_fn = _tools_by_name.get(name)
    if not tool_fn:
        log.error("Unknown tool requested: %s (available: %s)",
                  name, list(_tools_by_name.keys()))
        return {"result": None, "error": f"Unknown tool: {name}"}

    log.log(25, "TOOL %s(%s)", name, str(args)[:200])  # AGENT level
    log.debug("  tool args full: %s", args)
    t0 = time.monotonic()
    try:
        result = await tool_fn.ainvoke(args)
        result_str = str(result)
        elapsed_ms = (time.monotonic() - t0) * 1000

        # Anti-1008: truncate large results
        if len(result_str) > cfg.TOOL_RESULT_MAX_LENGTH:
            log.warning("Truncating %s result: %d → %d chars",
                        name, len(result_str), cfg.TOOL_RESULT_MAX_LENGTH)
            result_str = result_str[:cfg.TOOL_RESULT_MAX_LENGTH] + "...(truncated)"

        log.debug("Tool %s completed in %.0fms (%d chars)",
                 name, elapsed_ms, len(result_str))
        log.debug("  result preview: %s", result_str[:500])
        return {"result": result_str, "error": None}

    except Exception as e:
        elapsed_ms = (time.monotonic() - t0) * 1000
        log.error("Tool %s failed in %.0fms: %s", name, elapsed_ms, e,
                  exc_info=True)
        return {"result": None, "error": str(e)}


# Build compile-time graph
_graph = StateGraph(ToolState)
_graph.add_node("execute", _execute_node)
_graph.set_entry_point("execute")
_graph.add_edge("execute", END)
_executor = _graph.compile()


def _looks_like_phone_number(value: str) -> bool:
    cleaned = re.sub(r"[^\d+*#]", "", value or "")
    return len(cleaned) >= 3


def _extract_url(text: str) -> str | None:
    m = re.search(r"https?://[^\s,]+", text or "")
    return m.group(0).rstrip(".,)") if m else None


def _extract_contact_numbers(text: str) -> list[str]:
    numbers: list[str] = []
    for line in (text or "").splitlines():
        m = re.search(r":\s*([+\d][\d\s()\-]{4,})", line)
        if m:
            phone = re.sub(r"[^\d+*#]", "", m.group(1))
            if phone:
                numbers.append(phone)
    return numbers


def _build_plan(tool_name: str, tool_args: dict) -> list[dict]:
    """Planner agent: build an ordered execution plan for the request."""
    plan = [{"tool": tool_name, "args": dict(tool_args), "reason": "requested"}]

    if tool_name == "open_website":
        raw = str(tool_args.get("url", "")).strip()
        if raw and not raw.startswith(("http://", "https://")) and (" " in raw or "." not in raw):
            plan = [
                {"tool": "find_website_url", "args": {"name": raw}, "reason": "resolve official URL first"},
                {"tool": "open_website", "args": {"url": raw}, "reason": "open resolved URL"},
            ]

    if tool_name == "adb_make_call":
        value = str(tool_args.get("phone_number", "")).strip()
        if value and not _looks_like_phone_number(value):
            plan = [
                {"tool": "adb_search_contacts", "args": {"name": value}, "reason": "resolve contact to number"},
                {"tool": "adb_make_call", "args": {"phone_number": value}, "reason": "call resolved number"},
            ]

    if tool_name == "adb_send_sms":
        value = str(tool_args.get("phone_number", "")).strip()
        if value and not _looks_like_phone_number(value):
            plan = [
                {"tool": "adb_search_contacts", "args": {"name": value}, "reason": "resolve contact to number"},
                {"tool": "adb_send_sms", "args": dict(tool_args), "reason": "send SMS to resolved number"},
            ]

    return plan


def _summarize_plan(plan: list[dict]) -> str:
    steps = []
    for step in plan:
        name = step["tool"]
        agent = _tool_to_agent.get(name, "unknown")
        steps.append(f"{agent}.{name}")
    return " -> ".join(steps)


def _apply_step_dependencies(plan: list[dict], index: int, previous_result: str):
    """Planner dependency resolver: map outputs from prior steps into next step args."""
    if index <= 0 or index >= len(plan):
        return

    prev_tool = plan[index - 1]["tool"]
    curr = plan[index]

    if prev_tool == "find_website_url" and curr["tool"] == "open_website":
        resolved = _extract_url(previous_result)
        if resolved:
            curr["args"]["url"] = resolved

    if prev_tool == "adb_search_contacts" and curr["tool"] in {"adb_make_call", "adb_send_sms"}:
        numbers = _extract_contact_numbers(previous_result)
        if len(numbers) == 1:
            curr["args"]["phone_number"] = numbers[0]


async def execute_tool(tool_name: str, tool_args: dict) -> dict:
    """
    Main entry point — execute a Gemini tool call via LangGraph.

    Returns: {"result": str, "status": "success"|"error"}
    """
    log.debug("Planner input: %s (args_keys=%s)", tool_name, list(tool_args.keys()))

    # ── Backend refusal gate ──────────────────────────────
    if _refusal_active and tool_name not in _REFUSAL_EXEMPT:
        log.warning("Refusal mode BLOCKED tool: %s", tool_name)
        return {
            "result": "Tool execution refused. Stacy is currently in refusal mode.",
            "status": "refused",
        }

    plan = _build_plan(tool_name, tool_args)
    log.info("Planner plan (%d step%s): %s",
             len(plan), "" if len(plan) == 1 else "s", _summarize_plan(plan))

    t0 = time.monotonic()
    last_result = ""

    for idx, step in enumerate(plan):
        _apply_step_dependencies(plan, idx, last_result)

        step_tool = step["tool"]
        step_args = step["args"]
        agent = _tool_to_agent.get(step_tool, "unknown")
        log.debug("Planner step %d/%d: agent=%s tool=%s reason=%s args=%s",
                  idx + 1, len(plan), agent, step_tool, step.get("reason", ""), step_args)

        state = ToolState(
            tool_name=step_tool,
            tool_args=step_args,
            result=None,
            error=None,
        )
        final = await _executor.ainvoke(state)

        if final.get("error"):
            elapsed_ms = (time.monotonic() - t0) * 1000
            log.warning("Planner step failed: %s in %.0fms: %s",
                        step_tool, elapsed_ms, final["error"])
            return {"result": f"Error: {final['error']}", "status": "error"}

        last_result = final.get("result", "")

        # If contact resolution is ambiguous, stop and let model ask user.
        if step_tool == "adb_search_contacts" and idx < len(plan) - 1:
            matches = _extract_contact_numbers(last_result)
            if len(matches) != 1:
                log.info("Planner halted after contact search (matches=%d): requires disambiguation",
                         len(matches))
                return {"result": last_result, "status": "success"}

    elapsed_ms = (time.monotonic() - t0) * 1000
    log.debug("Planner complete: %s in %.0fms", _summarize_plan(plan), elapsed_ms)
    return {"result": last_result, "status": "success"}
