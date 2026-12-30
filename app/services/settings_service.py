from pymongo.database import Database
from app.config import settings


def get_settings_map(db: Database) -> dict[str, str]:
    docs = db.app_settings.find({})
    data = {str(doc["_id"]): str(doc.get("value", "")) for doc in docs}
    return {
        "smtp_email": data.get("smtp_email") or settings.smtp_email,
        "smtp_host": data.get("smtp_host") or settings.smtp_host,
        "smtp_port": data.get("smtp_port") or str(settings.smtp_port),
        "smtp_app_password": data.get("smtp_app_password") or settings.smtp_app_password,
        "sender_name": data.get("sender_name") or settings.sender_name,
        "gemini_api_key": data.get("gemini_api_key") or settings.gemini_api_key,
        "gemini_model": data.get("gemini_model") or settings.gemini_model,
        "dry_run": data.get("dry_run") or ("true" if settings.dry_run else "false"),
        "send_delay_seconds": data.get("send_delay_seconds") or str(settings.send_delay_seconds),
        "resume_url": data.get("resume_url", ""),
    }


def get_public_settings(db: Database) -> dict:
    raw = get_settings_map(db)
    return {
        "smtp_email": raw["smtp_email"],
        "smtp_host": raw["smtp_host"],
        "smtp_port": int(raw["smtp_port"]),
        "has_smtp_app_password": bool(raw["smtp_app_password"].strip()),
        "sender_name": raw["sender_name"],
        "has_gemini_api_key": bool(raw["gemini_api_key"].strip()),
        "gemini_model": raw["gemini_model"],
        "dry_run": raw["dry_run"].lower() == "true",
        "send_delay_seconds": float(raw["send_delay_seconds"]),
        "resume_url": raw["resume_url"],
    }


def update_settings_map(db: Database, updates: dict[str, str]) -> dict:
    for key, value in updates.items():
        if value is None:
            continue
        db.app_settings.update_one(
            {"_id": key},
            {"$set": {"value": str(value)}},
            upsert=True,
        )
    return get_public_settings(db)
