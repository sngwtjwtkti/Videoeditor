"""Chat brain: message -> edit operations -> new EDL + explanation."""
from __future__ import annotations

import os

from engine.edl import normalize
from engine.planner import build_plan

from . import local
from .ops import apply_ops, explain


def which_brain() -> str:
    if os.environ.get("CUTROOM_BRAIN") == "local":
        return "local"
    return "claude" if os.environ.get("ANTHROPIC_API_KEY") else "local"


def _short_error(ex: Exception) -> str:
    msg = getattr(ex, "message", None) or str(ex)
    body = getattr(ex, "body", None)
    if isinstance(body, dict):
        msg = (body.get("error") or {}).get("message") or msg
    return f"{type(ex).__name__}: {str(msg)[:200]}"


def check_claude() -> dict:
    """Free health check: counting tokens is not billed, but it validates the key and model."""
    if which_brain() != "claude":
        return {"brain": "local", "ok": True, "detail": "No ANTHROPIC_API_KEY set: the free local brain is used."}
    from . import claude

    try:
        import anthropic

        n = anthropic.Anthropic().messages.count_tokens(model=claude.MODEL, system=claude.SYSTEM, tools=[claude.TOOL],
                                                       messages=[{"role": "user", "content": "make it shorter"}])
        return {"brain": "claude", "ok": True, "model": claude.MODEL, "input_tokens_per_message_base": n.input_tokens}
    except Exception as ex:
        return {"brain": "claude", "ok": False, "model": claude.MODEL, "detail": _short_error(ex)}


def chat(message: str, edl: dict, analysis: dict, history: list[dict] | None = None,
         force_local: bool = False, at: float | None = None) -> dict:
    edl = normalize(edl)
    plan = build_plan(edl, analysis)
    brain = "local" if force_local else which_brain()
    usage = None
    if brain == "claude":
        from . import claude

        try:
            out = claude.respond(message, edl, analysis, plan, history, at)
            usage = out.get("usage")
        except Exception as ex:  # network/API trouble: fall back so the user is never stuck
            out = local.respond(message, edl, analysis, plan, at)
            out["reply"] = f"(Claude failed: {_short_error(ex)}. Used the free editor instead.) " + out["reply"]
            brain = "local"
    else:
        out = local.respond(message, edl, analysis, plan, at)
    new_edl, errors = apply_ops(edl, out["ops"], analysis, plan)
    new_plan = build_plan(new_edl, analysis)
    return {"reply": out["reply"], "ops": out["ops"], "errors": errors, "edl": new_edl,
            "changed": new_edl != edl, "summary": explain(edl, new_edl, plan, new_plan),
            "brain": brain, "usage": usage, "duration": round(new_plan.duration, 2)}


def first_edit(edl: dict, analysis: dict) -> dict | None:
    """Claude makes the first edit itself. Returns None when Claude isn't available (defaults are used)."""
    if which_brain() != "claude":
        return None
    from . import claude

    edl = normalize(edl)
    plan = build_plan(edl, analysis)
    try:
        out = claude.direct(edl, analysis, plan)
    except Exception as ex:
        return {"error": _short_error(ex)}
    new_edl, errors = apply_ops(edl, out["ops"], analysis, plan)
    new_plan = build_plan(new_edl, analysis)
    return {"reply": out["reply"], "edl": new_edl, "errors": errors, "usage": out.get("usage"),
            "summary": explain(edl, new_edl, plan, new_plan), "duration": round(new_plan.duration, 2)}
