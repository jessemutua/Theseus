# engine/session.py
#
# CHANGES FROM v0.1.0:
#   CONFIG_DEFAULTS replaces grammar_path with primitives_path + concepts_path.
#   TheseusSession.initialise() signature updated to match.
#   tools.initialise() call updated to pass primitives_path and concepts_path.

import uuid
import time
import logging
from typing import Optional
from engine.planner import answer

logger = logging.getLogger(__name__)

SESSION_MAX_TURNS = 8

CONFIG_DEFAULTS = {
    "db_path":         "data/analytical/analytical_events.duckdb",
    "primitives_path": "engine/grammar/primitives.yaml",
    "concepts_path":   "engine/grammar/concepts.yaml",
    "objects_path":    "data/config/client/payd/objects.yaml",
    "context_path":    "data/config/client/payd/context.yaml",
}


class TheseusSession:
    def __init__(self):
        self.session_id = str(uuid.uuid4())
        self.created_at = time.time()
        self.title      = ""
        self.history    = []
        self.config     = {}

    def initialise(
        self,
        db_path:         str,
        primitives_path: str,
        concepts_path:   str,
        objects_path:    str,
        context_path:    str,
    ) -> "TheseusSession":
        self.config = {
            "db_path":         db_path,
            "primitives_path": primitives_path,
            "concepts_path":   concepts_path,
            "objects_path":    objects_path,
            "context_path":    context_path,
        }
        return self

    @property
    def turn_count(self) -> int:
        return len(self.history)

    @property
    def is_exhausted(self) -> bool:
        return self.turn_count >= SESSION_MAX_TURNS

    @property
    def depth_display(self) -> str:
        return f"{self.turn_count} of {SESSION_MAX_TURNS}"

    def ask(self, question: str) -> dict:
        if not self.config:
            raise RuntimeError("Session not initialised. Call session.initialise() first.")

        if self.is_exhausted:
            return self._exhausted_response()

        import engine.tools as tools
        tools.initialise(
            db_path=         self.config["db_path"],
            primitives_path= self.config["primitives_path"],
            concepts_path=   self.config["concepts_path"],
            objects_path=    self.config["objects_path"],
        )

        logger.info(
            f"[session] ask — session={self.session_id[:8]} "
            f"turn={self.turn_count + 1} question='{question[:60]}'"
        )

        raw  = answer(
            question=      question,
            history=       self._build_history_context(),
            cached_schema= None,
            context_path=  self.config["context_path"],
        )

        turn = self._build_turn(question, raw)
        self.history.append(turn)

        if not self.title:
            self.title = question[:60]

        logger.info(
            f"[session] turn complete — status={turn['status']} "
            f"depth={self.turn_count}"
        )

        return {
            **turn,
            "session_id":    self.session_id,
            "session_depth": self.turn_count,
            "depth_display": self.depth_display,
            "exhausted":     self.is_exhausted,
        }

    def _build_history_context(self) -> list:
        context = []
        for turn in self.history:
            heading    = turn.get("heading") or ""
            subheading = turn.get("subheading") or ""
            finding    = f"{heading} — {subheading}".strip(" —") if heading else ""
            context.append({
                "question":    turn["question"],
                "finding":     finding,
                "object_used": turn.get("object_used", ""),
                "reasoning":   turn.get("reasoning", ""),
            })
        return context

    def _build_turn(self, question: str, raw: dict) -> dict:
        heading    = raw.get("heading") or ""
        subheading = raw.get("subheading") or ""
        can_answer = raw.get("can_answer", False)

        status = "success" if (can_answer and heading) else "partial"

        object_used = ""
        for step in raw.get("steps", []):
            args = step.get("args", {})
            if args.get("object_name"):
                object_used = args["object_name"]
                break

        return {
            "question":            question,
            "heading":             heading,
            "subheading":          subheading,
            "evidence":            raw.get("evidence", []),
            "opportunity":         raw.get("opportunity", ""),
            "action":              raw.get("action", ""),
            "chart_spec":          raw.get("chart_spec"),
            "suggested_followups": raw.get("suggested_followups", []),
            "reasoning":           raw.get("reasoning", ""),
            "steps":               raw.get("steps", []),
            "status":              status,
            "can_answer":          can_answer,
            "object_used":         object_used,
            "error":               None,
            "failed_step":         None,
            "timestamp":           time.time(),
        }

    def _exhausted_response(self) -> dict:
        return {
            "session_id":          self.session_id,
            "session_depth":       self.turn_count,
            "depth_display":       self.depth_display,
            "exhausted":           True,
            "status":              "error",
            "can_answer":          False,
            "reasoning":           "",
            "steps":               [],
            "heading":             None,
            "subheading":          None,
            "evidence":            [],
            "opportunity":         None,
            "action":              None,
            "chart_spec":          None,
            "suggested_followups": [],
            "error":               "Session depth limit reached. Start a new session.",
            "failed_step":         None,
            "question":            "",
            "object_used":         "",
            "timestamp":           time.time(),
        }

    def to_dict(self) -> dict:
        return {
            "session_id":    self.session_id,
            "title":         self.title or "Untitled session",
            "turn_count":    self.turn_count,
            "created_at":    self.created_at,
            "exhausted":     self.is_exhausted,
            "depth_display": self.depth_display,
            "history":       self.history,
        }

    def to_summary(self) -> dict:
        return {
            "session_id":    self.session_id,
            "title":         self.title or "Untitled session",
            "turn_count":    self.turn_count,
            "created_at":    self.created_at,
            "exhausted":     self.is_exhausted,
            "depth_display": self.depth_display,
        }