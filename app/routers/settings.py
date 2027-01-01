import smtplib
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth import require_admin
from app.database import get_db
from app.schemas import SettingsOut, SettingsUpdate
from app.services.email_service import fetch_gmail_access_token
from app.services.resume_service import fetch_resume_from_url
from app.services.settings_service import (
    get_public_settings,
    get_settings_map,
    update_settings_map,
)

router = APIRouter(prefix="/api/admin/settings", tags=["settings"])


class TestResumeRequest(BaseModel):
    resume_url: str | None = None


@router.get("", response_model=SettingsOut)
def read_settings(_: str = Depends(require_admin)) -> SettingsOut:
    db = get_db()
    return SettingsOut(**get_public_settings(db))


@router.put("", response_model=SettingsOut)
def write_settings(
    payload: SettingsUpdate,
    _: str = Depends(require_admin),
) -> SettingsOut:
    updates: dict[str, str] = {}
    if payload.smtp_email is not None:
        updates["smtp_email"] = payload.smtp_email.strip()
    if payload.smtp_host is not None:
        updates["smtp_host"] = payload.smtp_host.strip()
    if payload.smtp_port is not None:
        updates["smtp_port"] = str(payload.smtp_port)
    if payload.smtp_app_password is not None and payload.smtp_app_password.strip():
        updates["smtp_app_password"] = payload.smtp_app_password.strip()
    if payload.sender_name is not None:
        updates["sender_name"] = payload.sender_name.strip()
    if payload.gemini_api_key is not None and payload.gemini_api_key.strip():
        updates["gemini_api_key"] = payload.gemini_api_key.strip()
    if payload.gemini_model is not None:
        updates["gemini_model"] = payload.gemini_model.strip()
    if payload.dry_run is not None:
        updates["dry_run"] = "true" if payload.dry_run else "false"
    if payload.send_delay_seconds is not None:
        updates["send_delay_seconds"] = str(max(0.0, payload.send_delay_seconds))
    if payload.resume_url is not None:
        cleaned_url = payload.resume_url.strip()
        if cleaned_url:
            try:
                fetch_resume_from_url(cleaned_url)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        updates["resume_url"] = cleaned_url
    if payload.gmail_client_id is not None:
        updates["gmail_client_id"] = payload.gmail_client_id.strip()
    if payload.gmail_client_secret is not None and payload.gmail_client_secret.strip():
        updates["gmail_client_secret"] = payload.gmail_client_secret.strip()
    if payload.gmail_refresh_token is not None and payload.gmail_refresh_token.strip():
        updates["gmail_refresh_token"] = payload.gmail_refresh_token.strip()

    db = get_db()
    return SettingsOut(**update_settings_map(db, updates))


@router.post("/test-resume")
def test_resume_download(
    payload: TestResumeRequest | None = None,
    _: str = Depends(require_admin),
) -> dict:
    db = get_db()
    runtime = get_settings_map(db)
    target_url = (
        payload.resume_url.strip()
        if payload and payload.resume_url is not None
        else runtime["resume_url"].strip()
    )
    if not target_url:
        raise HTTPException(status_code=400, detail="Please enter a resume link first")

    try:
        pdf_bytes, filename = fetch_resume_from_url(target_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    size_kb = round(len(pdf_bytes) / 1024, 1)
    return {
        "ok": True,
        "filename": filename,
        "size_kb": size_kb,
        "message": f"Downloaded {filename} ({size_kb} KB) successfully",
    }


@router.post("/test-smtp")
def test_smtp_connection(_: str = Depends(require_admin)) -> dict:
    db = get_db()
    runtime = get_settings_map(db)

    smtp_email = runtime["smtp_email"].strip()
    smtp_password = runtime["smtp_app_password"].strip()
    smtp_host = runtime["smtp_host"].strip() or "smtp.gmail.com"
    smtp_port = int(runtime["smtp_port"] or 587)
    gmail_client_id = runtime["gmail_client_id"].strip()
    gmail_client_secret = runtime["gmail_client_secret"].strip()
    gmail_refresh_token = runtime["gmail_refresh_token"].strip()

    if gmail_client_id and gmail_client_secret and gmail_refresh_token:
        token, err = fetch_gmail_access_token(
            gmail_client_id, gmail_client_secret, gmail_refresh_token
        )
        if not token:
            raise HTTPException(status_code=400, detail=err)
        return {
            "ok": True,
            "message": f"Gmail OAuth2 verified over HTTPS (sending as {smtp_email or 'authorized account'})",
        }

    if not smtp_email or not smtp_password:
        raise HTTPException(
            status_code=400,
            detail="Configure Gmail OAuth2 credentials or SMTP email + App Password first",
        )

    try:
        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15) as server:
                server.login(smtp_email, smtp_password)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(smtp_email, smtp_password)
        return {"ok": True, "message": f"Authenticated successfully as {smtp_email}"}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"SMTP login failed: {exc}") from exc
