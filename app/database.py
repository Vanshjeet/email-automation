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


DEFAULT_ROLES = [
    "Software Engineer",
    "Backend Developer",
    "Frontend Developer",
    "Full Stack Developer",
    "Python Developer",
    "Data Analyst",
    "AI / ML Engineer",
    "DevOps Engineer",
    "Intern / Entry Level",
]

DEFAULT_DESTINATIONS = [
    ("hr", "HR / Recruiter"),
    ("employee", "Employee"),
    ("random_person", "Random Person"),
]

DEFAULT_SOURCES = [
    ("linkedin", "LinkedIn"),
    ("not_certain", "Not Certain"),
]

DEFAULT_TEMPLATES = [
    {
        "name": "HR — LinkedIn Application Follow-Up",
        "subject_template": "Application for {{job_role}} at {{company_name}} (via LinkedIn)",
        "body_template": (
            "Hi Hiring Team,\n\n"
            "I came across the {{job_role}} opening at {{company_name}} on LinkedIn and wanted to reach out directly to express my strong interest.\n\n"
            "I have hands-on experience building scalable software solutions and would love the opportunity to contribute to {{company_name}}'s engineering team. "
            "I've attached my resume for your review.\n\n"
            "Thank you for your time and consideration.\n\n"
            "Best regards,\n"
            "{{sender_name}}"
        ),
        "rule": ("hr", "any", "linkedin", 20),
    },
    {
        "name": "HR — General Outreach",
        "subject_template": "Interest in {{job_role}} Opportunities at {{company_name}}",
        "body_template": (
            "Hi Hiring Team,\n\n"
            "I hope you're doing well. I am reaching out to express my interest in {{job_role}} opportunities at {{company_name}}.\n\n"
            "I would welcome the chance to share how my skills and project experience align with your team's goals. "
            "Please find my resume attached for your consideration.\n\n"
            "Best regards,\n"
            "{{sender_name}}"
        ),
        "rule": ("hr", "any", "any", 10),
    },
    {
        "name": "Employee — Referral / Coffee Chat (LinkedIn)",
        "subject_template": "Quick question regarding {{job_role}} role at {{company_name}}",
        "body_template": (
            "Hi there,\n\n"
            "I noticed the {{job_role}} role at {{company_name}} on LinkedIn and wanted to connect. "
            "I'm very interested in joining {{company_name}} and would greatly appreciate any advice on the team or a brief referral if my background looks like a fit.\n\n"
            "I've attached my resume for quick reference—no pressure at all, and thank you for your time!\n\n"
            "Best regards,\n"
            "{{sender_name}}"
        ),
        "rule": ("employee", "any", "linkedin", 20),
    },
    {
        "name": "Employee — General Networking",
        "subject_template": "Reaching out about {{job_role}} work at {{company_name}}",
        "body_template": (
            "Hi there,\n\n"
            "I hope your week is going well! I'm exploring {{job_role}} roles and really admire what the team at {{company_name}} is building.\n\n"
            "If you have a minute or know whether your team is currently looking for someone with my background, I'd be grateful to connect. "
            "My resume is attached for context.\n\n"
            "Best regards,\n"
            "{{sender_name}}"
        ),
        "rule": ("employee", "any", "any", 10),
    },
    {
        "name": "Random Contact — General Inquiry",
        "subject_template": "Connecting regarding {{job_role}} at {{company_name}}",
        "body_template": (
            "Hello,\n\n"
            "I hope this email finds you well. I am currently seeking {{job_role}} opportunities and wanted to reach out to see if you could point me in the right direction at {{company_name}}.\n\n"
            "I've attached my resume in case it's helpful to pass along to the hiring team. Thank you very much for your time!\n\n"
            "Best regards,\n"
            "{{sender_name}}"
        ),
        "rule": ("random_person", "any", "any", 10),
    },
]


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

    # Seed email destinations if empty
    if target_db.email_destinations.count_documents({}) == 0:
        for key, label in DEFAULT_DESTINATIONS:
            target_db.email_destinations.insert_one(
                {
                    "id": next_sequence(target_db, "email_destinations"),
                    "key": key,
                    "label": label,
                    "is_active": True,
                    "created_at": now,
                }
            )

    # Seed job sources if empty
    if target_db.job_sources.count_documents({}) == 0:
        for key, label in DEFAULT_SOURCES:
            target_db.job_sources.insert_one(
                {
                    "id": next_sequence(target_db, "job_sources"),
                    "key": key,
                    "label": label,
                    "is_active": True,
                    "created_at": now,
                }
            )

    # Seed job roles if empty
    if target_db.job_roles.count_documents({}) == 0:
        for role in DEFAULT_ROLES:
            target_db.job_roles.insert_one(
                {
                    "id": next_sequence(target_db, "job_roles"),
                    "name": role,
                    "is_active": True,
                    "created_at": now,
                }
            )

    # Seed templates and rules if empty
    if target_db.templates.count_documents({}) == 0:
        for item in DEFAULT_TEMPLATES:
            tmpl_id = next_sequence(target_db, "templates")
            target_db.templates.insert_one(
                {
                    "id": tmpl_id,
                    "name": item["name"],
                    "subject_template": item["subject_template"],
                    "body_template": item["body_template"],
                    "created_at": now,
                    "updated_at": now,
                }
            )
            dest, role, source, priority = item["rule"]
            target_db.template_rules.insert_one(
                {
                    "id": next_sequence(target_db, "template_rules"),
                    "email_destination": dest,
                    "job_role": role,
                    "job_source": source,
                    "template_id": tmpl_id,
                    "priority": priority,
                    "created_at": now,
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
