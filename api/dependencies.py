import api.database as db
from engine.session import TheseusSession


def reconstruct_session(session_row: dict) -> TheseusSession:
    session            = TheseusSession()
    session.session_id = session_row["session_id"]
    session.created_at = session_row["created_at"]
    session.title      = session_row["title"]
    session.config     = session_row["config"]
    session.history    = db.get_turns(session_row["session_id"])
    return session


def plain_error(raw: str) -> str:
    if "Unknown tool" in raw:
        tool = raw.split("'")[1] if "'" in raw else "unknown"
        return f"The planner used a tool that does not exist ({tool}). Try rephrasing your question."
    if "Parser Error" in raw or "syntax error" in raw:
        return "A query could not be executed due to a syntax error. Try asking the question differently."
    if "Session not found" in raw:
        return "Session not found. Please start a new session."
    return f"An unexpected error occurred: {raw[:200]}"