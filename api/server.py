import uuid
import time
import asyncio
from typing import Optional
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# --- swap this one import when the real engine is ready ---
from api.mock_session import MockSession as TheseusSession
# from engine.session import TheseusSession
# ----------------------------------------------------------

app = FastAPI(title="Theseus API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory session store
_sessions: dict[str, TheseusSession] = {}


# ---------- request / response models ----------

class NewSessionResponse(BaseModel):
    session_id:   str
    title:        str
    turn_count:   int
    depth_display: str
    created_at:   float
    exhausted:    bool

class AskRequest(BaseModel):
    session_id: str
    question:   str

class AskResponse(BaseModel):
    session_id:          str
    session_depth:       int
    depth_display:       str
    can_answer:          bool
    exhausted:           bool = False
    finding:             str
    evidence:            list
    chart_spec:          Optional[dict]
    recommendation:      str
    suggested_followups: list

class SessionSummary(BaseModel):
    session_id:   str
    title:        str
    turn_count:   int
    depth_display: str
    created_at:   float
    exhausted:    bool


# ---------- endpoints ----------

@app.post("/session/new", response_model=NewSessionResponse)
def new_session():
    session = TheseusSession()

    # When switching to real engine uncomment and set your paths:
    # session.initialise(
    #     db_path="data/theseus.duckdb",
    #     grammar_path="engine/fintech_analysis_definition.yaml",
    #     objects_path="engine/payd_objects.yaml",
    #     context_path="engine/payd_context.yaml",
    # )

    _sessions[session.session_id] = session
    return session.to_dict()


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest):
    session = _sessions.get(body.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")
    if not body.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    result = session.ask(body.question)
    return result


@app.get("/sessions", response_model=list[SessionSummary])
def list_sessions():
    return [s.to_dict() for s in _sessions.values()]


@app.get("/session/{session_id}", response_model=dict)
def get_session(session_id: str):
    session = _sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")
    return session.to_dict()


@app.delete("/session/{session_id}")
def delete_session(session_id: str):
    if session_id not in _sessions:
        raise HTTPException(status_code=404, detail="Session not found.")
    del _sessions[session_id]
    return {"deleted": session_id}


@app.get("/schema")
def get_schema():
    # Returns hardcoded example questions for the empty state UI
    # When real engine is live this calls session.schema directly
    return {
        "example_questions": [
            "Which payment corridors are losing margin?",
            "Which users from the last 30 days look credit-ready?",
            "Which B2B clients are pulling back?",
        ],
        "objects": ["LeakyCorridors", "HighValueUser", "AtRiskClient"],
    }


@app.get("/health")
def health():
    return {"status": "ok", "active_sessions": len(_sessions), "timestamp": time.time()}