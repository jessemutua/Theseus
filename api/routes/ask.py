from email.mime import base
import time
import traceback
from typing import Optional

from fastapi import APIRouter, HTTPException
import api.database as db
from api.models import AskRequest, AskResponse
from api.dependencies import reconstruct_session, plain_error
from engine.planner import suggest_starters

router = APIRouter()


@router.post("/ask", response_model=AskResponse)
def ask(body: AskRequest):
    if not body.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    session_row = db.get_session(body.session_id)
    if not session_row:
        raise HTTPException(status_code=404, detail="Session not found.")

    session = reconstruct_session(session_row)

    try:
        result = session.ask(body.question)

        db.write_turn(body.session_id, result)
        db.update_session(
            session_id= body.session_id,
            title=      session.title,
            turn_count= session.turn_count,
            exhausted=  session.is_exhausted,
        )

        return {
            "status":              result.get("status", "success"),
            "session_id":          body.session_id,
            "session_depth":       session.turn_count,
            "depth_display":       session.depth_display,
            "exhausted":           session.is_exhausted,
            "can_answer":          result.get("can_answer", False),
            "reasoning":           result.get("reasoning", ""),
            "steps":               result.get("steps", []),
            "heading":             result.get("heading"),
            "subheading":          result.get("subheading"),
            "evidence":            result.get("evidence", []),
            "opportunity":         result.get("opportunity"),
            "action":              result.get("action"),
            "chart_spec":          result.get("chart_spec"),
            "suggested_followups": result.get("suggested_followups", []),
            "intent":              result.get("intent"),
            "result_ids":          result.get("result_ids", []),
            "error":               result.get("error"),
            "failed_step":         result.get("failed_step"),
        }

    except (ValueError, Exception) as e:
        traceback.print_exc()
        raw = str(e)
        return {
            "status":              "error",
            "session_id":          body.session_id,
            "session_depth":       session.turn_count,
            "depth_display":       session.depth_display,
            "exhausted":           session.is_exhausted,
            "can_answer":          False,
            "reasoning":           "",
            "steps":               [],
            "finding":             None,
            "evidence":            [],
            "chart_spec":          None,
            "recommendation":      None,
            "suggested_followups": [],
            "error":               plain_error(raw),
            "failed_step":         {"error": raw},
        }


@router.get("/schema")
def get_schema():
    from engine.planner import suggest_starters
    from pathlib import Path

    base         = Path(__file__).resolve().parent.parent.parent
    context_path = base / "data" / "config" / "client" / "payd" / "context.yaml"
    objects_path = base / "data" / "config" / "client" / "payd" / "objects.yaml"

    try:
        starters = suggest_starters(context_path=context_path, objects_path=objects_path)
    except Exception as e:
        print("suggest_starters failed:", e)
        starters = []

    return {
        "example_questions": starters,
        "objects": ["User", "Corridor", "Client"],
    }


@router.get("/health")
def health():
    sessions = db.list_sessions()
    return {
        "status":          "ok",
        "active_sessions": len(sessions),
        "timestamp":       time.time(),
    }