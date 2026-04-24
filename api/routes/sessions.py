from fastapi import APIRouter, HTTPException
import api.database as db
from api.models import NewSessionResponse, SessionSummary
from api.dependencies import reconstruct_session
from engine.session import TheseusSession

router = APIRouter()

REQUIRED_SLOTS = ["objects_path", "context_path"]

SLOT_LABELS = {
    "objects_path": "Objects definition",
    "context_path": "Business description",
}

GRAMMAR_PATH = "config/platform/fintech_analysis_definition.yaml"


@router.post("/session/new", response_model=NewSessionResponse)
def new_session():
    config = db.get_config()

    missing = [k for k in REQUIRED_SLOTS if not config[k]["is_set"]]
    if missing:
        missing_labels = [SLOT_LABELS[k] for k in missing]
        raise HTTPException(
            status_code=400,
            detail=f"Cannot start session. Missing config: {', '.join(missing_labels)}.",
        )

    session = TheseusSession()
    session.initialise(
        db_path=      config["db_url"]["value"],
        grammar_path= GRAMMAR_PATH,
        objects_path= config["objects_path"]["value"],
        context_path= config["context_path"]["value"],
    )

    db.create_session(
        session_id= session.session_id,
        created_at= session.created_at,
        config=     session.config,
    )

    return {
        "session_id":    session.session_id,
        "title":         "Untitled session",
        "turn_count":    0,
        "depth_display": "0 of 8",
        "created_at":    session.created_at,
        "exhausted":     False,
    }


@router.get("/sessions", response_model=list[SessionSummary])
def list_sessions():
    return db.list_sessions()


@router.get("/session/{session_id}")
def get_session(session_id: str):
    session_row = db.get_session(session_id)
    if not session_row:
        raise HTTPException(status_code=404, detail="Session not found.")
    turns = db.get_turns(session_id)
    return {**session_row, "history": turns}


@router.delete("/session/{session_id}")
def delete_session(session_id: str):
    deleted = db.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"deleted": session_id}