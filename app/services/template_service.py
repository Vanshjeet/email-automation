import re
from pymongo import ASCENDING
from pymongo.database import Database


DESTINATION_LABELS = {
    "hr": "HR / Recruiter",
    "employee": "Employee",
    "random_person": "General Contact",
    "any": "Any Destination",
}

SOURCE_LABELS = {
    "linkedin": "LinkedIn",
    "not_certain": "Not Certain",
    "any": "Any Source",
}


def match_template_strict(
    db: Database,
    email_destination: str,
    job_role: str,
    job_source: str,
) -> tuple[dict | None, bool]:
    """
    Match template strictly against configured template_rules.
    Returns (template_doc, rule_matched).
    """
    rules = list(db.template_rules.find({}))
    templates_by_id = {
        t["id"]: t for t in db.templates.find({})
    }

    role_norm = job_role.strip().lower()
    best_tmpl = None
    best_key = (-1, -1, 0)

    for rule in rules:
        tmpl = templates_by_id.get(rule.get("template_id"))
        if not tmpl:
            continue

        r_dest = rule.get("email_destination", "any")
        r_role = str(rule.get("job_role", "any")).strip().lower()
        r_src = rule.get("job_source", "any")

        if r_dest not in ("any", email_destination):
            continue
        if r_role not in ("any", role_norm):
            continue
        if r_src not in ("any", job_source):
            continue

        specificity = (
            (4 if r_dest == email_destination else 0)
            + (2 if r_role == role_norm else 0)
            + (1 if r_src == job_source else 0)
        )
        sort_key = (specificity, int(rule.get("priority", 0)), -int(rule["id"]))
        if sort_key > best_key:
            best_key = sort_key
            best_tmpl = tmpl

    if best_tmpl is not None:
        return best_tmpl, True
    return None, False


def match_template(
    db: Database,
    email_destination: str,
    job_role: str,
    job_source: str,
) -> dict | None:
    tmpl, _ = match_template_strict(db, email_destination, job_role, job_source)
    if tmpl is not None:
        return tmpl
    return db.templates.find_one({}, sort=[("id", ASCENDING)])


def _resolve_option_label(
    db: Database | None,
    collection_name: str,
    key: str,
    fallback_map: dict[str, str],
) -> str:
    if db is not None:
        doc = db[collection_name].find_one({"key": key})
        if doc and doc.get("label"):
            return str(doc["label"])
    return fallback_map.get(key, key.replace("_", " ").title())


def _apply_optional_key_field(
    text: str,
    placeholder: str,
    label_pattern: str,
    value: str,
) -> str:
    cleaned = value.strip()
    if cleaned:
        return text.replace(placeholder, cleaned)

    escaped_ph = re.escape(placeholder)
    # Remove full line like "Job id : {{job_id}}" or "{{job_id}}"
    text = re.sub(
        rf"(?im)^[ \t]*(?:{label_pattern}\s*[:\-]\s*)?{escaped_ph}[ \t]*\r?\n?",
        "",
        text,
    )
    # Remove inline occurrences like "Job id : {{job_id}}" if embedded in a line/subject
    text = re.sub(
        rf"(?i)\b{label_pattern}\s*[:\-]?\s*{escaped_ph}",
        "",
        text,
    )
    text = text.replace(placeholder, "")
    return text


def render_template(
    subject_template: str,
    body_template: str,
    *,
    company_name: str,
    job_role: str,
    job_source: str,
    email_destination: str,
    sender_name: str,
    recipient_email: str,
    job_id: str = "",
    job_title: str = "",
    db: Database | None = None,
) -> tuple[str, str]:
    safe_company = company_name.strip() or "your team"
    role_val = job_role.strip()
    source_label = _resolve_option_label(db, "job_sources", job_source, SOURCE_LABELS)
    dest_label = _resolve_option_label(db, "email_destinations", email_destination, DESTINATION_LABELS)

    replacements = {
        "{{company_name}}": safe_company,
        "{{company_type}}": role_val,
        "{{job_role}}": role_val,
        "{{job_source}}": source_label,
        "{{recipient_type}}": dest_label,
        "{{sender_name}}": sender_name.strip() or "Applicant",
        "{{recipient_email}}": recipient_email.strip(),
    }

    subject = subject_template
    body = body_template
    for token, value in replacements.items():
        subject = subject.replace(token, value)
        body = body.replace(token, value)

    for ph, label_pat, val in (
        ("{{job_id}}", r"job\s*id", job_id),
        ("{{job_title}}", r"job\s*title", job_title),
    ):
        subject = _apply_optional_key_field(subject, ph, label_pat, val)
        body = _apply_optional_key_field(body, ph, label_pat, val)

    subject = re.sub(r"[ \t]{2,}", " ", subject).strip()
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    return subject, body
