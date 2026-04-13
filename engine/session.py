import uuid
import time
from dataclasses import dataclass, field
from typing import Optional
from engine import tools
from engine.planner import answer, answer_stream

SESSION_MAX_TURNS = 8

@dataclass
class SessionTurn:
    question: str
    finding: str
    recommendation: str
    evidence: list
    chart_spec: Optional[dict]
    suggested_followups: list
    result_ids: list
    timestamp: float = field(default_factory=time.time)

@dataclass
class TheseusSession:
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: float = field(default_factory=time.time)
    title: str = ""
    history: list = field(default_factory=list)
    schema: dict = field(default_factory=dict)
    _initialised: bool = False

    def initialise(self, db_path: str, grammar_path: str, objects_path: str, context_path: str):
        tools.initialise(db_path, grammar_path, objects_path)
        self.schema = tools.describe_schema()
        self.context_path = context_path
        self._initialised = True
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

    def _extract_result_ids(self, results: list) -> list:
        ids = []
        for step in results:
            r = step.get("result", {})
            if isinstance(r, dict) and r.get("result_id"):
                ids.append(r["result_id"])
        return ids

    def _format_response(self, raw: dict) -> dict:
        finding_block = raw.get("finding", {})

        return {
            "session_id":          self.session_id,
            "session_depth":       self.turn_count,
            "can_answer":          raw.get("can_answer", False),
            "finding":             finding_block.get("headline", ""),
            "evidence":            finding_block.get("evidence", []),
            "chart_spec":          finding_block.get("chart_spec", None),
            "recommendation":      finding_block.get("recommendation", ""),
            "suggested_followups": finding_block.get("suggested_followups", []),
            "reasoning":           raw.get("reasoning", ""),
        }

    def ask(self, question: str) -> dict:
        if not self._initialised:
            raise RuntimeError("Session not initialised. Call session.initialise() first.")

        if self.is_exhausted:
            return {
                "session_id":    self.session_id,
                "session_depth": self.turn_count,
                "can_answer":    False,
                "exhausted":     True,
                "finding":       "This session has reached its depth limit. Your findings are saved. Start a new session to continue investigating.",
                "evidence":      [],
                "chart_spec":    None,
                "recommendation": "",
                "suggested_followups": [],
            }

        raw = answer(
            question=question,
            history=self._build_history_context(),
            cached_schema=self.schema,
        )

        formatted = self._format_response(raw)

        turn = SessionTurn(
            question=question,
            finding=formatted["finding"],
            recommendation=formatted["recommendation"],
            evidence=formatted["evidence"],
            chart_spec=formatted["chart_spec"],
            suggested_followups=formatted["suggested_followups"],
            result_ids=self._extract_result_ids(raw.get("results", [])),
        )
        self.history.append(turn)

        if not self.title:
            self.title = question[:60]

        formatted["session_depth"] = self.turn_count
        return formatted

    def ask_stream(self, question: str):
        if not self._initialised:
            raise RuntimeError("Session not initialised. Call session.initialise() first.")

        if self.is_exhausted:
            yield {
                "type":    "exhausted",
                "message": "This session has reached its depth limit. Start a new session to continue.",
            }
            return

        full_finding = ""
        full_rec = ""
        chart_spec = None
        evidence = []
        followups = []

        for chunk in answer_stream(
            question=question,
            history=self._build_history_context(),
            cached_schema=self.schema,
        ):
            chunk_type = chunk.get("type")

            if chunk_type == "token":
                full_finding += chunk.get("text", "")
                yield chunk

            elif chunk_type == "evidence":
                evidence = chunk.get("data", [])
                yield chunk

            elif chunk_type == "chart":
                chart_spec = chunk.get("spec", None)
                yield chunk

            elif chunk_type == "recommendation":
                full_rec = chunk.get("text", "")
                yield chunk

            elif chunk_type == "followups":
                followups = chunk.get("questions", [])
                yield chunk

            elif chunk_type == "done":
                turn = SessionTurn(
                    question=question,
                    finding=full_finding,
                    recommendation=full_rec,
                    evidence=evidence,
                    chart_spec=chart_spec,
                    suggested_followups=followups,
                    result_ids=chunk.get("result_ids", []),
                )
                self.history.append(turn)

                if not self.title:
                    self.title = question[:60]

                yield {
                    "type":          "done",
                    "session_depth": self.turn_count,
                    "session_id":    self.session_id,
                }

    def _build_history_context(self) -> list:
        context = []
        for turn in self.history:
            context.append({
                "role":    "user",
                "content": turn.question,
            })
            context.append({
                "role":    "assistant",
                "content": f"{turn.finding} {turn.recommendation}".strip(),
            })
        return context

    def to_dict(self) -> dict:
        return {
            "session_id":  self.session_id,
            "title":       self.title or "Untitled session",
            "turn_count":  self.turn_count,
            "created_at":  self.created_at,
            "exhausted":   self.is_exhausted,
            "depth_display": self.depth_display,
            "history": [
                {
                    "question":           t.question,
                    "finding":            t.finding,
                    "recommendation":     t.recommendation,
                    "evidence":           t.evidence,
                    "chart_spec":         t.chart_spec,
                    "suggested_followups": t.suggested_followups,
                    "timestamp":          t.timestamp,
                }
                for t in self.history
            ],
        }