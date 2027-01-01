import base64
from email.message import EmailMessage
import html
import re
import smtplib
import socket
import httpx
from pymongo.database import Database

from app.services.resume_service import fetch_resume_from_url
from app.services.settings_service import get_settings_map


def _connect_ipv4_socket(host: str, port: int, timeout: float) -> socket.socket:
    last_err: OSError | None = None
    for family, socktype, proto, _, sockaddr in socket.getaddrinfo(
        host, port, socket.AF_INET, socket.SOCK_STREAM
    ):
        sock = socket.socket(family, socktype, proto)
        sock.settimeout(timeout)
        try:
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            last_err = exc
            sock.close()
    if last_err is not None:
        raise last_err
    raise OSError(f"Could not resolve IPv4 address for {host}:{port}")


class _IPv4SMTP(smtplib.SMTP):
    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return _connect_ipv4_socket(host, port, timeout)


class _IPv4SMTP_SSL(smtplib.SMTP_SSL):
    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        sock = _connect_ipv4_socket(host, port, timeout)
        return self.context.wrap_socket(sock, server_hostname=self._host)


def _plain_text_to_html(body: str) -> str:
    """Convert plain-text email body into responsive HTML paragraphs that wrap to any device width."""
    normalized = body.replace("\r\n", "\n").replace("\r", "\n").strip()
    paragraphs = re.split(r"\n{2,}", normalized)
    html_parts: list[str] = []
    for para in paragraphs:
        escaped = html.escape(para.strip())
        # Preserve intentional single line breaks (e.g. signatures, Job ID / Job Title)
        escaped = escaped.replace("\n", "<br>\n")
        html_parts.append(
            f'<p style="margin:0 0 14px 0;line-height:1.55;">{escaped}</p>'
        )
    inner = "\n".join(html_parts)
    return (
        '<!DOCTYPE html><html><body style="margin:0;padding:0;'
        'font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Arial,sans-serif;'
        'font-size:14px;color:#111827;">'
        f"{inner}"
        "</body></html>"
    )


def fetch_gmail_access_token(
    client_id: str, client_secret: str, refresh_token: str
) -> tuple[str | None, str]:
    """Exchange a Gmail OAuth2 refresh token for a short-lived access token over HTTPS."""
    try:
        resp = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=15.0,
        )
    except Exception as exc:
        return None, f"Gmail OAuth token request failed: {exc}"

    if resp.status_code != 200:
        detail = resp.text[:250]
        try:
            data = resp.json()
            detail = data.get("error_description") or data.get("error") or detail
        except Exception:
            pass
        return None, f"Gmail OAuth token error ({resp.status_code}): {detail}"

    token = resp.json().get("access_token")
    if not token:
        return None, "Gmail OAuth response did not include access_token"
    return str(token), ""


def _send_via_gmail_api(
    client_id: str,
    client_secret: str,
    refresh_token: str,
    msg: EmailMessage,
) -> tuple[bool, str]:
    """Send an EmailMessage using the Gmail REST API over HTTPS (port 443)."""
    access_token, err = fetch_gmail_access_token(client_id, client_secret, refresh_token)
    if not access_token:
        return False, err

    raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    try:
        resp = httpx.post(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"raw": raw_b64},
            timeout=20.0,
        )
    except Exception as exc:
        return False, f"Gmail API send request failed: {exc}"

    if 200 <= resp.status_code < 300:
        return True, ""
    detail = resp.text[:250]
    try:
        data = resp.json()
        detail = data.get("error", {}).get("message") or detail
    except Exception:
        pass
    return False, f"Gmail API error ({resp.status_code}): {detail}"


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
    gmail_client_id = runtime["gmail_client_id"].strip()
    gmail_client_secret = runtime["gmail_client_secret"].strip()
    gmail_refresh_token = runtime["gmail_refresh_token"].strip()
    has_gmail_oauth = bool(gmail_client_id and gmail_client_secret and gmail_refresh_token)

    if dry_run:
        return True, "", True

    if not has_gmail_oauth and (not smtp_email or not smtp_password):
        return (
            False,
            "Configure Gmail OAuth2 (Client ID, Secret, Refresh Token) or SMTP credentials in Admin Settings",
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
    msg.add_alternative(_plain_text_to_html(body), subtype="html")

    if attachment is not None:
        pdf_bytes, filename = attachment
        msg.add_attachment(
            pdf_bytes,
            maintype="application",
            subtype="pdf",
            filename=filename,
        )

    if has_gmail_oauth:
        ok, err = _send_via_gmail_api(
            gmail_client_id, gmail_client_secret, gmail_refresh_token, msg
        )
        return ok, err, False

    try:
        if smtp_port == 465:
            with _IPv4SMTP_SSL(smtp_host, smtp_port, timeout=20) as server:
                server.login(smtp_email, smtp_password)
                server.send_message(msg)
        else:
            with _IPv4SMTP(smtp_host, smtp_port, timeout=20) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(smtp_email, smtp_password)
                server.send_message(msg)
        return True, "", False
    except (TimeoutError, socket.timeout) as exc:
        return (
            False,
            f"SMTP connection timed out ({smtp_host}:{smtp_port}). Note: Render's free tier blocks/drops outbound SMTP ports 587/465 — run the backend locally or use an HTTPS email API.",
            False,
        )
    except OSError as exc:
        if getattr(exc, "errno", None) == 101:
            return (
                False,
                "Network unreachable over SMTP (Render's free tier blocks outbound SMTP ports 587/465; use a paid Render plan, run backend locally, or use an HTTPS email API).",
                False,
            )
        return False, str(exc), False
    except Exception as exc:
        return False, str(exc), False
