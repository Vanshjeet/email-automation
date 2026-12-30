import re
from fastapi import APIRouter, Depends, HTTPException, status
from pymongo import ASCENDING, DESCENDING

from app.auth import require_admin
from app.database import get_db, next_sequence, utc_now_iso
from app.schemas import (
    RuleMatchPreviewRequest,
    TemplateCreate,
    TemplateOut,
    TemplateRuleCreate,
    TemplateRuleOut,
    TemplateUpdate,
)
from app.services.settings_service import get_settings_map
from app.services.template_service import (
    match_template,
    match_template_strict,
    render_template,
)

router = APIRouter(tags=["templates"])


def _doc_to_template_out(doc: dict) -> TemplateOut:
    return TemplateOut(
        id=int(doc["id"]),
        name=doc["name"],
        subject_template=doc["subject_template"],
        body_template=doc["body_template"],
        created_at=doc["created_at"],
        updated_at=doc["updated_at"],
    )


@router.get("/api/templates/summary", response_model=list[TemplateOut])
def list_templates_public() -> list[TemplateOut]:
    db = get_db()
    docs = db.templates.find({}).sort("id", ASCENDING)
    return [_doc_to_template_out(d) for d in docs]


@router.get("/api/templates/match-variables")
def get_matched_template_variables(
    email_destination: str,
    job_role: str,
    job_source: str,
) -> dict:
    db = get_db()
    runtime = get_settings_map(db)
    tmpl, has_rule = match_template_strict(db, email_destination, job_role, job_source)
    if not has_rule or not tmpl:
        return {
            "has_matching_rule": False,
            "template_id": None,
            "template_name": None,
            "has_job_id": False,
            "has_job_title": False,
            "has_sender_name": False,
            "subject_template": "",
            "body_template": "",
            "default_sender_name": runtime["sender_name"],
        }
    combined = f"{tmpl.get('subject_template', '')}\n{tmpl.get('body_template', '')}"
    return {
        "has_matching_rule": True,
        "template_id": int(tmpl["id"]),
        "template_name": tmpl["name"],
        "has_job_id": "{{job_id}}" in combined,
        "has_job_title": "{{job_title}}" in combined,
        "has_sender_name": "{{sender_name}}" in combined,
        "subject_template": tmpl.get("subject_template", ""),
        "body_template": tmpl.get("body_template", ""),
        "default_sender_name": runtime["sender_name"],
    }


@router.get("/api/admin/templates", response_model=list[TemplateOut])
def list_templates_admin(_: str = Depends(require_admin)) -> list[TemplateOut]:
    db = get_db()
    docs = db.templates.find({}).sort("id", ASCENDING)
    return [_doc_to_template_out(d) for d in docs]


@router.post(
    "/api/admin/templates",
    response_model=TemplateOut,
    status_code=status.HTTP_201_CREATED,
)
def create_template(
    payload: TemplateCreate,
    _: str = Depends(require_admin),
) -> TemplateOut:
    db = get_db()
    name = payload.name.strip()
    existing = db.templates.find_one(
        {"name": {"$regex": f"^{re.escape(name)}$", "$options": "i"}}
    )
    if existing:
        raise HTTPException(
            status_code=409,
            detail="A template with this name already exists",
        )

    now = utc_now_iso()
    doc = {
        "id": next_sequence(db, "templates"),
        "name": name,
        "subject_template": payload.subject_template.strip(),
        "body_template": payload.body_template.strip(),
        "created_at": now,
        "updated_at": now,
    }
    db.templates.insert_one(doc)
    return _doc_to_template_out(doc)


@router.put("/api/admin/templates/{template_id}", response_model=TemplateOut)
def update_template(
    template_id: int,
    payload: TemplateUpdate,
    _: str = Depends(require_admin),
) -> TemplateOut:
    db = get_db()
    existing = db.templates.find_one({"id": template_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Template not found")

    name = payload.name.strip() if payload.name is not None else existing["name"]
    subject = (
        payload.subject_template.strip()
        if payload.subject_template is not None
        else existing["subject_template"]
    )
    body = (
        payload.body_template.strip()
        if payload.body_template is not None
        else existing["body_template"]
    )
    now = utc_now_iso()

    db.templates.update_one(
        {"id": template_id},
        {
            "$set": {
                "name": name,
                "subject_template": subject,
                "body_template": body,
                "updated_at": now,
            }
        },
    )
    updated = db.templates.find_one({"id": template_id})
    return _doc_to_template_out(updated)


@router.delete("/api/admin/templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_template(template_id: int, _: str = Depends(require_admin)) -> None:
    db = get_db()
    if db.templates.count_documents({}) <= 1:
        raise HTTPException(
            status_code=400,
            detail="Cannot delete the last remaining template",
        )
    res = db.templates.delete_one({"id": template_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Template not found")
    db.template_rules.delete_many({"template_id": template_id})


@router.get("/api/admin/rules", response_model=list[TemplateRuleOut])
def list_rules(_: str = Depends(require_admin)) -> list[TemplateRuleOut]:
    db = get_db()
    templates_by_id = {t["id"]: t["name"] for t in db.templates.find({})}
    rules = db.template_rules.find({}).sort([("priority", DESCENDING), ("id", ASCENDING)])
    return [
        TemplateRuleOut(
            id=int(r["id"]),
            email_destination=r["email_destination"],
            job_role=r["job_role"],
            job_source=r["job_source"],
            template_id=int(r["template_id"]),
            template_name=templates_by_id.get(r["template_id"]),
            priority=int(r["priority"]),
            created_at=r["created_at"],
        )
        for r in rules
    ]


@router.post(
    "/api/admin/rules",
    response_model=TemplateRuleOut,
    status_code=status.HTTP_201_CREATED,
)
def create_rule(
    payload: TemplateRuleCreate,
    _: str = Depends(require_admin),
) -> TemplateRuleOut:
    db = get_db()
    tmpl = db.templates.find_one({"id": payload.template_id})
    if not tmpl:
        raise HTTPException(status_code=404, detail="Target template not found")

    now = utc_now_iso()
    doc = {
        "id": next_sequence(db, "template_rules"),
        "email_destination": payload.email_destination,
        "job_role": payload.job_role.strip() or "any",
        "job_source": payload.job_source,
        "template_id": payload.template_id,
        "priority": payload.priority,
        "created_at": now,
    }
    db.template_rules.insert_one(doc)
    return TemplateRuleOut(
        id=int(doc["id"]),
        email_destination=doc["email_destination"],
        job_role=doc["job_role"],
        job_source=doc["job_source"],
        template_id=int(doc["template_id"]),
        template_name=tmpl["name"],
        priority=int(doc["priority"]),
        created_at=doc["created_at"],
    )


@router.delete("/api/admin/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rule(rule_id: int, _: str = Depends(require_admin)) -> None:
    db = get_db()
    res = db.template_rules.delete_one({"id": rule_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Rule not found")


@router.post("/api/admin/rules/preview")
def preview_rule_match(
    payload: RuleMatchPreviewRequest,
    _: str = Depends(require_admin),
) -> dict:
    db = get_db()
    tmpl = None
    if payload.template_id is not None:
        tmpl = db.templates.find_one({"id": payload.template_id})
    if tmpl is None:
        tmpl = match_template(
            db,
            payload.email_destination,
            payload.job_role,
            payload.job_source,
        )
    if not tmpl:
        raise HTTPException(status_code=404, detail="No templates available")
    runtime = get_settings_map(db)
    subject, body = render_template(
        tmpl["subject_template"],
        tmpl["body_template"],
        company_name=payload.company_name,
        job_role=payload.job_role,
        job_source=payload.job_source,
        email_destination=payload.email_destination,
        sender_name=(
            payload.sender_name
            if payload.sender_name is not None
            else runtime["sender_name"]
        ),
        recipient_email="hr@example.com",
        job_id=payload.job_id,
        job_title=payload.job_title,
        db=db,
    )
    return {
        "template_id": int(tmpl["id"]),
        "template_name": tmpl["name"],
        "subject": subject,
        "body": body,
    }
