import uuid
import time

SESSION_MAX_TURNS = 8

MOCK_RESPONSES = {
    "default": {
        "can_answer": True,
        "finding": "EU→NG and US→TZ are actively loss-making corridors. EU→NG lost $18,589 across 12,459 transactions. US→TZ lost $7,860 across 6,853 transactions.",
        "evidence": [
            {"corridor": "EU→NG", "margin_usd": -18589, "tx_count": 12459, "margin_decay_velocity": -0.000087},
            {"corridor": "US→TZ", "margin_usd": -7860,  "tx_count": 6853,  "margin_decay_velocity": -0.000061},
            {"corridor": "EU→ZA", "margin_usd": 54799,  "tx_count": 9821,  "margin_decay_velocity": 0.000012},
            {"corridor": "US→KE", "margin_usd": 71135,  "tx_count": 14302, "margin_decay_velocity": 0.000034},
            {"corridor": "EU→GH", "margin_usd": 8201,   "tx_count": 4100,  "margin_decay_velocity": -0.000105},
        ],
        "chart_spec": {
            "mark": "bar",
            "encoding": {
                "x": {"field": "corridor",   "type": "nominal"},
                "y": {"field": "margin_usd", "type": "quantitative"},
                "color": {
                    "condition": {"test": "datum.margin_usd < 0", "value": "#E24B4A"},
                    "value": "#1D9E75"
                }
            }
        },
        "recommendation": "Suspend EU→NG fee discounts immediately. Review provider contracts on US→TZ — the corridor is structurally loss-making at current provider cost. Both corridors require intervention before next billing cycle.",
        "suggested_followups": [
            "Which EU→NG users have the highest transaction volume?",
            "How long has EU→NG been losing margin?",
            "Show me all corridors ranked by true margin."
        ],
    },
    "credit": {
        "can_answer": True,
        "finding": "744 users have a regularity score above the credit-ready benchmark of 0.4248, indicating strong behavioral patterns within their first 30 days.",
        "evidence": [
            {"user_id": "a1b2c3", "regularity_score": 0.91, "tx_count_30d": 12, "growth_velocity": 1.4},
            {"user_id": "d4e5f6", "regularity_score": 0.87, "tx_count_30d": 9,  "growth_velocity": 1.2},
            {"user_id": "g7h8i9", "regularity_score": 0.83, "tx_count_30d": 11, "growth_velocity": 1.6},
            {"user_id": "j0k1l2", "regularity_score": 0.79, "tx_count_30d": 8,  "growth_velocity": 1.1},
            {"user_id": "m3n4o5", "regularity_score": 0.76, "tx_count_30d": 10, "growth_velocity": 1.3},
        ],
        "chart_spec": {
            "mark": "point",
            "encoding": {
                "x": {"field": "tx_count_30d",    "type": "quantitative"},
                "y": {"field": "regularity_score", "type": "quantitative"},
                "color": {
                    "condition": {"test": "datum.regularity_score > 0.4248", "value": "#1D9E75"},
                    "value": "#888780"
                }
            }
        },
        "recommendation": "Prioritise the 744 credit-ready users for lending product outreach this week. Focus first on users with regularity_score above 0.8 and tx_count_30d above 8 — that cohort shows the strongest behavioral signal.",
        "suggested_followups": [
            "What corridors do the credit-ready users primarily use?",
            "How does the credit-ready cohort's volume compare to the rest?",
            "Which credit-ready users have been active in the last 7 days?"
        ],
    },
    "churn": {
        "can_answer": True,
        "finding": "74 of 500 B2B clients show sustained declining weekly activity. The top at-risk client has an activity velocity of -0.961, indicating near-complete disengagement.",
        "evidence": [
            {"b2b_client_id": "358c840a", "activity_velocity": -0.961, "weeks_with_activity": 7,  "total_volume_usd": 142000},
            {"b2b_client_id": "9f2e1b3c", "activity_velocity": -0.887, "weeks_with_activity": 9,  "total_volume_usd": 98000},
            {"b2b_client_id": "4a7d6e8f", "activity_velocity": -0.812, "weeks_with_activity": 11, "total_volume_usd": 211000},
            {"b2b_client_id": "c1b2a3d4", "activity_velocity": -0.774, "weeks_with_activity": 8,  "total_volume_usd": 67000},
            {"b2b_client_id": "e5f6g7h8", "activity_velocity": -0.731, "weeks_with_activity": 6,  "total_volume_usd": 183000},
        ],
        "chart_spec": {
            "mark": "bar",
            "encoding": {
                "x": {"field": "activity_velocity", "type": "quantitative"},
                "y": {"field": "b2b_client_id",     "type": "nominal", "sort": "x"},
                "color": {"value": "#E24B4A"}
            }
        },
        "recommendation": "Contact client 358c840a this week — at -0.961 velocity they are weeks from full churn. Assign account management outreach to the top 10 at-risk clients before their next billing cycle.",
        "suggested_followups": [
            "What corridors does client 358c840a use?",
            "How much revenue would we lose if the top 10 at-risk clients churned?",
            "Which at-risk clients have been active in the last 14 days?"
        ],
    },
    "unknown": {
        "can_answer": False,
        "finding": "I can't answer that from the current data model. The available questions cover corridor margin, user credit-readiness, and B2B client churn. Try asking one of those, or contact your Theseus administrator to expand the object library.",
        "evidence": [],
        "chart_spec": None,
        "recommendation": "",
        "suggested_followups": [
            "Which corridors are losing margin?",
            "Which users from the last 30 days look credit-ready?",
            "Which B2B clients are pulling back?"
        ],
    }
}

def _route_question(question: str) -> str:
    q = question.lower()
    if any(w in q for w in ["corridor", "margin", "bleeding", "leak", "loss"]):
        return "default"
    if any(w in q for w in ["credit", "ready", "user", "regularity", "lend"]):
        return "credit"
    if any(w in q for w in ["churn", "client", "b2b", "risk", "pulling", "agency"]):
        return "churn"
    return "unknown"


class MockSession:
    def __init__(self):
        self.session_id   = str(uuid.uuid4())
        self.created_at   = time.time()
        self.title        = ""
        self.history      = []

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
        if self.is_exhausted:
            return {
                "session_id":          self.session_id,
                "session_depth":       self.turn_count,
                "depth_display":       self.depth_display,
                "can_answer":          False,
                "exhausted":           True,
                "finding":             "This session has reached its depth limit. Your findings are saved. Start a new session to continue investigating.",
                "evidence":            [],
                "chart_spec":          None,
                "recommendation":      "",
                "suggested_followups": [],
            }

        key      = _route_question(question)
        response = MOCK_RESPONSES[key].copy()

        self.history.append({
            "question": question,
            "finding":  response["finding"],
        })

        if not self.title:
            self.title = question[:60]

        return {
            **response,
            "session_id":    self.session_id,
            "session_depth": self.turn_count,
            "depth_display": self.depth_display,
            "exhausted":     False,
        }

    def to_dict(self) -> dict:
        return {
            "session_id":    self.session_id,
            "title":         self.title or "Untitled session",
            "turn_count":    self.turn_count,
            "depth_display": self.depth_display,
            "created_at":    self.created_at,
            "exhausted":     self.is_exhausted,
        }