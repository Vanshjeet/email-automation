import json
import time
from typing import Literal
from pydantic import BaseModel
from pymongo.database import Database

from app.database import utc_now_iso
from app.services.settings_service import get_settings_map


PERSONAL_EMAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "yahoo.co.in",
    "yahoo.co.uk",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "msn.com",
    "icloud.com",
    "me.com",
    "mac.com",
    "proton.me",
    "protonmail.com",
    "aol.com",
    "zoho.com",
    "yandex.com",
    "rediffmail.com",
    "gmx.com",
    "mail.com",
}


class GeminiCompanyResult(BaseModel):
    found: bool
    company_name: str
    reason: str


def extract_domain(email: str) -> str:
    parts = email.strip().lower().split("@")
    if len(parts) != 2:
        return ""
    return parts[1].strip()


def resolve_company_from_email(
    db: Database,
    email: str,
) -> tuple[str, Literal["found", "not_found"], str]:
    """
    Resolve company name from email domain using MongoDB cache and Gemini API.
    Returns (company_name, status, reason).
    """
    domain = extract_domain(email)
    if not domain or "." not in domain:
        return "", "not_found", "Invalid email domain"

    if domain in PERSONAL_EMAIL_DOMAINS:
        return (
            "",
            "not_found",
            f"Personal domain (@{domain}) — fill manually or flag for next schedule",
        )

    # Check MongoDB domain cache first
    cached = db.company_cache.find_one({"_id": domain})
    if cached is not None:
        if cached.get("status") == "found" and cached.get("company_name"):
            return (
                str(cached["company_name"]),
                "found",
                f"Matched from cache ({domain})",
            )
        return "", "not_found", f"Previously marked unresolved ({domain})"

    runtime = get_settings_map(db)
    api_key = runtime["gemini_api_key"].strip()
    model_name = runtime["gemini_model"].strip() or "gemini-3.5-flash-lite"

    if not api_key:
        return (
            "",
            "not_found",
            "Gemini API key not configured — fill manually or add key in Admin Settings",
        )

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        prompt = (
            "Given the recipient email address below, identify the official company or organization name "
            "associated with its domain.\n"
            "Rules:\n"
            "- If it is a recognizable company or startup domain, return found=true and the clean official "
            "company name (e.g., 'careers@stripe.com' -> 'Stripe', 'hr@razorpay.com' -> 'Razorpay').\n"
            "- If the domain is generic, parked, ambiguous, or you are not confident what company it belongs to, "
            "return found=false and company_name=''.\n"
            f"Email: {email.strip()}"
        )
        response = None
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=0.0,
                        response_mime_type="application/json",
                        response_schema=GeminiCompanyResult,
                    ),
                )
                break
            except Exception as exc:
                last_exc = exc
                err_str = str(exc).upper()
                is_transient = any(
                    code in err_str for code in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")
                )
                if is_transient and attempt < 2:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                raise

        if response is None and last_exc is not None:
            raise last_exc
        parsed = json.loads(response.text or "{}")
        company_name = str(parsed.get("company_name", "")).strip()
        found = bool(parsed.get("found", False)) and bool(company_name)
        reason = str(parsed.get("reason", "")).strip() or (
            f"Extracted by Gemini ({model_name})" if found else "Gemini could not determine company"
        )

        cache_status = "found" if found else "not_found"
        db.company_cache.update_one(
            {"_id": domain},
            {
                "$set": {
                    "company_name": company_name if found else "",
                    "status": cache_status,
                    "updated_at": utc_now_iso(),
                }
            },
            upsert=True,
        )
        return (company_name if found else ""), cache_status, reason
    except Exception as exc:
        return "", "not_found", f"Gemini lookup failed: {exc}"
