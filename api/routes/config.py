import shutil
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile, File
from pydantic import BaseModel

import api.database as db

router = APIRouter(prefix="/config", tags=["config"])

CONFIG_UPLOAD_DIR = Path("config/client/payd")

UPLOAD_KEY_MAP = {
    "semantic_mapping": ("grammar_path", "semantic_mapping.yaml"),
    "objects":          ("objects_path", "objects.yaml"),
    "context":          ("context_path", "context.yaml"),
}


class DbUrlRequest(BaseModel):
    db_url: str


@router.get("")
def get_config():
    return db.get_config()


@router.post("/upload")
async def upload_config(
    type: str,
    file: UploadFile = File(...),
):
    if type not in UPLOAD_KEY_MAP:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid type '{type}'. Must be one of: {list(UPLOAD_KEY_MAP.keys())}",
        )

    db_key, filename = UPLOAD_KEY_MAP[type]

    CONFIG_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    dest = CONFIG_UPLOAD_DIR / filename

    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)

    db.set_config(db_key, str(dest))

    return {"key": db_key, "path": str(dest), "filename": file.filename}


@router.post("/db-url")
def save_db_url(body: DbUrlRequest):
    if not body.db_url.strip():
        raise HTTPException(status_code=400, detail="db_url cannot be empty.")
    db.set_config("db_url", body.db_url.strip())
    return {"key": "db_url", "value": body.db_url.strip()}


@router.delete("/{type}")
def reset_config(type: str):
    valid = list(UPLOAD_KEY_MAP.keys()) + ["db_url"]
    if type not in valid:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid type '{type}'. Must be one of: {valid}",
        )

    db_key = "db_url" if type == "db_url" else UPLOAD_KEY_MAP[type][0]
    db.reset_config(db_key)
    return {"reset": db_key}