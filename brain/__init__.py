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


def chat(message: str, edl: dict, analysis: dict, history: list[dict] | None = None) -> dict:
    edl = normalize(edl)
    plan = build_plan(edl, analysis)
    brain = which_brain()
    usage = None
    if brain == "claude":
        from . import claude

        try:
            out = claude.respond(message, edl, analysis, plan, history)
            usage = out.get("usage")
        except Exception as ex:  # network/API trouble: fall back so the user is never stuck
            out = local.respond(message, edl, analysis, plan)
            out["reply"] = f"(Claude was unreachable: {type(ex).__name__}; used the quick editor.) " + out["reply"]
            brain = "local"
    else:
        out = local.respond(message, edl, analysis, plan)
    new_edl, errors = apply_ops(edl, out["ops"], analysis, plan)
    new_plan = build_plan(new_edl, analysis)
    return {"reply": out["reply"], "ops": out["ops"], "errors": errors, "edl": new_edl,
            "changed": new_edl != edl, "summary": explain(edl, new_edl, plan, new_plan),
            "brain": brain, "usage": usage, "duration": round(new_plan.duration, 2)}
