from datetime import datetime, timezone
from typing import Any
from fastapi import HTTPException, status
from pymongo import ASCENDING, MongoClient, ReturnDocument
from pymongo.database import Database
from pymongo.errors import PyMongoError

from app.auth import hash_password
from app.config import settings


_client: MongoClient | None = None
_db_override: Database | None = None
_initialized: bool = False


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def set_db_override(db: Database | None) -> None:
    global _db_override, _initialized
    _db_override = db
    _initialized = False


def reset_mongo_client() -> None:
    global _client, _initialized
    if _client is not None:
        _client.close()
        _client = None
    _initialized = False


def next_sequence(db: Database, name: str) -> int:
    doc = db.counters.find_one_and_update(
        {"_id": name},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return int(doc["seq"])


def init_db(db: Database | None = None) -> None:
    global _initialized
    target_db = db if db is not None else _get_raw_db()

    # Create indexes
    target_db.applications.create_index([("id", ASCENDING)], unique=True)
    target_db.applications.create_index([("status", ASCENDING)])
    target_db.applications.create_index([("email", ASCENDING)])
    target_db.batches.create_index([("id", ASCENDING)], unique=True)
    target_db.batches.create_index([("created_at", ASCENDING)])

    target_db.templates.create_index([("id", ASCENDING)], unique=True)
    target_db.templates.create_index([("name", ASCENDING)], unique=True)

    target_db.template_rules.create_index([("id", ASCENDING)], unique=True)
    target_db.job_roles.create_index([("id", ASCENDING)], unique=True)
    target_db.job_roles.create_index([("name", ASCENDING)], unique=True)
    target_db.email_destinations.create_index([("id", ASCENDING)], unique=True)
    target_db.email_destinations.create_index([("key", ASCENDING)], unique=True)
    target_db.job_sources.create_index([("id", ASCENDING)], unique=True)
    target_db.job_sources.create_index([("key", ASCENDING)], unique=True)
    target_db.admins.create_index([("id", ASCENDING)], unique=True)
    target_db.admins.create_index([("username", ASCENDING)], unique=True)

    now = utc_now_iso()

    # Seed initial admin user with salted PBKDF2-SHA256 password hash if empty
    if target_db.admins.count_documents({}) == 0:
        target_db.admins.insert_one(
            {
                "id": next_sequence(target_db, "admins"),
                "username": settings.admin_username.strip() or "admin",
                "password_hash": hash_password(settings.admin_password),
                "role": "admin",
                "created_at": now,
                "updated_at": now,
            }
        )

    # Seed default runtime settings if missing
    default_settings: dict[str, Any] = {
        "smtp_email": settings.smtp_email,
        "smtp_host": settings.smtp_host,
        "smtp_port": str(settings.smtp_port),
        "smtp_app_password": settings.smtp_app_password,
        "sender_name": settings.sender_name,
        "gemini_api_key": settings.gemini_api_key,
        "gemini_model": settings.gemini_model,
        "dry_run": "true",
        "send_delay_seconds": str(settings.send_delay_seconds),
        "resume_url": "",
        "gmail_client_id": "",
        "gmail_client_secret": "",
        "gmail_refresh_token": "",
    }
    for key, value in default_settings.items():
        target_db.app_settings.update_one(
            {"_id": key},
            {"$setOnInsert": {"value": str(value)}},
            upsert=True,
        )

    _initialized = True


def _get_raw_db() -> Database:
    global _client
    if _db_override is not None:
        return _db_override
    if not settings.mongodb_uri.strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MONGODB_URI is not configured in backend/.env",
        )
    if _client is None:
        _client = MongoClient(
            settings.mongodb_uri.strip(),
            serverSelectionTimeoutMS=5000,
            connectTimeoutMS=5000,
        )
    return _client[settings.mongodb_db_name.strip() or "email_automation"]


def get_db() -> Database:
    global _initialized
    try:
        db = _get_raw_db()
        if not _initialized:
            init_db(db)
        return db
    except HTTPException:
        raise
    except PyMongoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"MongoDB connection failed. Check MONGODB_URI in backend/.env ({exc})",
        ) from exc
