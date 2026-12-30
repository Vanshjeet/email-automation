from email.message import EmailMessage
import smtplib
from pymongo.database import Database

from app.services.resume_service import fetch_resume_from_url
from app.services.settings_service import get_settings_map


def send_single_email(
    db: Database,
    *,
    to_email: str,
    subject: str,
    body: str,
    cached_resume: tuple[bytes, str] | None = None,
    sender_name_override: str | None = None,
) -> tuple[bool, str, bool]:
    """
    Send one email via configured SMTP (or simulate if dry_run=true).
    Downloads resume PDF from resume_url when configured (or uses cached_resume).
    Returns (success, error_message, was_dry_run).
    """
    runtime = get_settings_map(db)
    dry_run = runtime["dry_run"].lower() == "true"
    smtp_email = runtime["smtp_email"].strip()
    sender_name = (sender_name_override or runtime["sender_name"]).strip() or smtp_email
    smtp_host = runtime["smtp_host"].strip() or "smtp.gmail.com"
    smtp_port = int(runtime["smtp_port"] or 587)
    smtp_password = runtime["smtp_app_password"].strip()
    resume_url = runtime["resume_url"].strip()

    if dry_run:
        return True, "", True

    if not smtp_email or not smtp_password:
        return (
            False,
            "SMTP email or Gmail App Password is not configured in Admin Settings / .env",
            False,
        )

    attachment: tuple[bytes, str] | None = cached_resume
    if attachment is None and resume_url:
        try:
            attachment = fetch_resume_from_url(resume_url)
        except ValueError as exc:
            return False, str(exc), False

    msg = EmailMessage()
    msg["From"] = f"{sender_name} <{smtp_email}>"
    msg["To"] = to_email.strip()
    msg["Subject"] = subject
    msg.set_content(body)

    if attachment is not None:
        pdf_bytes, filename = attachment
        msg.add_attachment(
            pdf_bytes,
            maintype="application",
            subtype="pdf",
            filename=filename,
        )

    try:
        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20) as server:
                server.login(smtp_email, smtp_password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(smtp_email, smtp_password)
                server.send_message(msg)
        return True, "", False
    except Exception as exc:
        return False, str(exc), False
