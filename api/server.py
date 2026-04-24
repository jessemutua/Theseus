import os
import logging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import api.database as db
from api.routes.sessions import router as sessions_router
from api.routes.ask      import router as ask_router
from api.routes.config   import router as config_router

logger = logging.getLogger(__name__)

app = FastAPI(title="Theseus API", version="0.1.0")

allowed_origins = os.getenv("ALLOWED_ORIGINS", "http://localhost:3000").split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=     allowed_origins,
    allow_credentials= False,
    allow_methods=     ["*"],
    allow_headers=     ["*"],
)


@app.on_event("startup")
def startup():
    db.initialise_db()
    logger.info("[server] Startup complete.")


app.include_router(sessions_router)
app.include_router(ask_router)
app.include_router(config_router)