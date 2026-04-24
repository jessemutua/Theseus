import json
import sqlite3
import uuid
import logging
from contextlib import contextmanager
from typing import Optional

logger = logging.getLogger(__name__)

DB_PATH = "data/theseus.db"

# ── Config defaults ───────────────────────────────────────────────────────────

CONFIG_DEFAULTS = {
    "grammar_path": (None,                  "platform"),
    "objects_path": (None,                  "platform"),
    "context_path": (None,                  "client"),
    "db_url":       ("data/theseus.duckdb", "client"),
}


# ── Connection ────────────────────────────────────────────────────────────────

@contextmanager
def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Schema ────────────────────────────────────────────────────────────────────

def initialise_db():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id  TEXT PRIMARY KEY,
                title       TEXT NOT NULL DEFAULT '',
                created_at  REAL NOT NULL,
                turn_count  INTEGER NOT NULL DEFAULT 0,
                exhausted   INTEGER NOT NULL DEFAULT 0,
                config      TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS turns (
                turn_id             TEXT PRIMARY KEY,
                session_id          TEXT NOT NULL,
                question            TEXT NOT NULL,
                finding             TEXT,
                evidence            TEXT NOT NULL DEFAULT '[]',
                chart_spec          TEXT,
                recommendation      TEXT,
                suggested_followups TEXT NOT NULL DEFAULT '[]',
                reasoning           TEXT NOT NULL DEFAULT '',
                steps               TEXT NOT NULL DEFAULT '[]',
                status              TEXT NOT NULL DEFAULT 'success',
                can_answer          INTEGER NOT NULL DEFAULT 1,
                object_used         TEXT NOT NULL DEFAULT '',
                error               TEXT,
                failed_step         TEXT,
                timestamp           REAL NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions (session_id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_turns_session_id
            ON turns (session_id)
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS config (
                key   TEXT PRIMARY KEY,
                value TEXT,
                tier  TEXT NOT NULL
            )
        """)

        for key, (value, tier) in CONFIG_DEFAULTS.items():
            conn.execute(
                """
                INSERT INTO config (key, value, tier)
                VALUES (?, ?, ?)
                ON CONFLICT (key) DO NOTHING
                """,
                (key, value, tier),
            )

    logger.info(f"[database] Initialised — {DB_PATH}")


# ── Sessions ──────────────────────────────────────────────────────────────────

def create_session(session_id: str, created_at: float, config: dict) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO sessions (session_id, title, created_at, turn_count, exhausted, config)
            VALUES (?, '', ?, 0, 0, ?)
            """,
            (session_id, created_at, json.dumps(config)),
        )
    logger.info(f"[database] Session created — {session_id[:8]}")


def get_session(session_id: str) -> Optional[dict]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()

    if not row:
        return None

    return _session_row_to_dict(row)


def list_sessions() -> list:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM sessions ORDER BY created_at DESC"
        ).fetchall()

    return [_session_row_to_dict(row) for row in rows]


def update_session(session_id: str, title: str, turn_count: int, exhausted: bool) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE sessions
            SET title = ?, turn_count = ?, exhausted = ?
            WHERE session_id = ?
            """,
            (title, turn_count, int(exhausted), session_id),
        )


def delete_session(session_id: str) -> bool:
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM sessions WHERE session_id = ?",
            (session_id,),
        )
    deleted = cursor.rowcount > 0
    if deleted:
        logger.info(f"[database] Session deleted — {session_id[:8]}")
    return deleted


# ── Turns ─────────────────────────────────────────────────────────────────────

def write_turn(session_id: str, turn: dict) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO turns (
                turn_id, session_id, question, finding, evidence,
                chart_spec, recommendation, suggested_followups,
                reasoning, steps, status, can_answer, object_used,
                error, failed_step, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                session_id,
                turn["question"],
                turn.get("finding"),
                json.dumps(turn.get("evidence", [])),
                json.dumps(turn.get("chart_spec")) if turn.get("chart_spec") else None,
                turn.get("recommendation"),
                json.dumps(turn.get("suggested_followups", [])),
                turn.get("reasoning", ""),
                json.dumps(turn.get("steps", [])),
                turn.get("status", "success"),
                int(turn.get("can_answer", True)),
                turn.get("object_used", ""),
                turn.get("error"),
                json.dumps(turn.get("failed_step")) if turn.get("failed_step") else None,
                turn.get("timestamp", 0),
            ),
        )
    logger.info(f"[database] Turn written — session={session_id[:8]} status={turn.get('status')}")


def get_turns(session_id: str) -> list:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM turns WHERE session_id = ? ORDER BY timestamp ASC",
            (session_id,),
        ).fetchall()

    return [_turn_row_to_dict(row) for row in rows]


# ── Config ────────────────────────────────────────────────────────────────────

def get_config() -> dict:
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM config").fetchall()

    result = {}
    for row in rows:
        key   = row["key"]
        value = row["value"]
        tier  = row["tier"]
        result[key] = {
            "value":  value,
            "tier":   tier,
            "is_set": value is not None,
        }
    return result


def set_config(key: str, value: str) -> None:
    if key not in CONFIG_DEFAULTS:
        raise ValueError(f"Unknown config key: {key}")
    with get_connection() as conn:
        conn.execute(
            "UPDATE config SET value = ? WHERE key = ?",
            (value, key),
        )
    logger.info(f"[database] Config updated — {key}")


def reset_config(key: str) -> None:
    if key not in CONFIG_DEFAULTS:
        raise ValueError(f"Unknown config key: {key}")
    default_value = CONFIG_DEFAULTS[key][0]
    with get_connection() as conn:
        conn.execute(
            "UPDATE config SET value = ? WHERE key = ?",
            (default_value, key),
        )
    logger.info(f"[database] Config reset — {key} → {default_value}")


# ── Row deserialisation ───────────────────────────────────────────────────────

def _session_row_to_dict(row: sqlite3.Row) -> dict:
    return {
        "session_id":    row["session_id"],
        "title":         row["title"] or "Untitled session",
        "created_at":    row["created_at"],
        "turn_count":    row["turn_count"],
        "exhausted":     bool(row["exhausted"]),
        "depth_display": f"{row['turn_count']} of 8",
        "config":        json.loads(row["config"]),
    }


def _turn_row_to_dict(row: sqlite3.Row) -> dict:
    return {
        "question":            row["question"],
        "finding":             row["finding"],
        "evidence":            json.loads(row["evidence"]),
        "chart_spec":          json.loads(row["chart_spec"]) if row["chart_spec"] else None,
        "recommendation":      row["recommendation"],
        "suggested_followups": json.loads(row["suggested_followups"]),
        "reasoning":           row["reasoning"],
        "steps":               json.loads(row["steps"]),
        "status":              row["status"],
        "can_answer":          bool(row["can_answer"]),
        "object_used":         row["object_used"],
        "error":               row["error"],
        "failed_step":         json.loads(row["failed_step"]) if row["failed_step"] else None,
        "timestamp":           row["timestamp"],
    }