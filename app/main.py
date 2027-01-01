from contextlib import asynccontextmanager
import logging
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware

from app.database import get_db
from app.routers import admin_templates, applications, auth, roles, settings, stats

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        get_db()
    except Exception as exc:
        logger.warning("MongoDB not ready on startup: %s", exc)
    yield


app = FastAPI(
    title="Job Application Email Automation",
    version="1.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://email-automation-frontend-flame.vercel.app",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(applications.router)
app.include_router(applications.batches_router)
app.include_router(admin_templates.router)
app.include_router(roles.router)
app.include_router(stats.router)
app.include_router(settings.router)


@app.get("/")
def root() -> dict:
    return {
        "name": "OutreachFlow API",
        "status": "ok",
        "frontend_dev_url": "http://localhost:5173",
    }


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(status_code=204)


@app.get("/api/health")
def health_check() -> dict:
    db = get_db()
    db.command("ping")
    return {"status": "ok", "database": "mongodb"}
