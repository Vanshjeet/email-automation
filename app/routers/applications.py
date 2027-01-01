import re
import time
from fastapi import APIRouter, HTTPException, Query, status
from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database

from app.database import get_db, next_sequence, utc_now_iso
from app.schemas import (
    ApplicationCreate,
    ApplicationOut,
    ApplicationUpdate,
    BatchItemOut,
    BatchOut,
    BatchSendRequest,
    BatchSendResponse,
    BatchSendResultItem,
    ProceedResponse,
    ProceedReviewItem,
)
from app.services.email_service import send_single_email
from app.services.gemini_service import resolve_company_from_email
from app.services.resume_service import fetch_resume_from_url
from app.services.settings_service import get_settings_map
from app.services.template_service import (
    match_template_strict,
    render_template,
)

router = APIRouter(prefix="/api/applications", tags=["applications"])
batches_router = APIRouter(prefix="/api/batches", tags=["batches"])


def _doc_to_application_out(db: Database, doc: dict) -> ApplicationOut:
    dup_count = db.applications.count_documents(
        {
            "email": doc["email"],
            "id": {"$ne": doc["id"]},
        }
    )

    tmpl_name = None
    if doc.get("template_id") is not None:
        t_doc = db.templates.find_one({"id": doc["template_id"]})
        if t_doc:
            tmpl_name = t_doc.get("name")

    _, has_rule = match_template_strict(
        db,
        doc["email_destination"],
        doc["job_role"],
        doc["job_source"],
    )

    return ApplicationOut(
        id=int(doc["id"]),
        email=doc["email"],
        company_name=doc.get("company_name", ""),
        has_manual_company=bool(doc.get("has_manual_company", False)),
        company_source=doc.get("company_source", "pending_gemini"),
        job_role=doc["job_role"],
        job_source=doc["job_source"],
        email_destination=doc["email_destination"],
        sender_name=doc.get("sender_name", ""),
        job_id=doc.get("job_id", ""),
        job_title=doc.get("job_title", ""),
        status=doc["status"],
        template_id=doc.get("template_id"),
        template_name=tmpl_name,
        rendered_subject=doc.get("rendered_subject", ""),
        rendered_body=doc.get("rendered_body", ""),
        error_message=doc.get("error_message", ""),
        created_at=doc["created_at"],
        updated_at=doc["updated_at"],
        sent_at=doc.get("sent_at"),
        duplicate_warning=dup_count > 0,
        missing_rule_warning=not has_rule,
    )


@router.get("", response_model=list[ApplicationOut])
def list_applications(
    status_filter: str | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None),
) -> list[ApplicationOut]:
    db = get_db()
    query: dict = {}

    if status_filter and status_filter != "all":
        query["status"] = status_filter

    if search and search.strip():
        escaped = re.escape(search.strip())
        regex = {"$regex": escaped, "$options": "i"}
        query["$or"] = [
            {"email": regex},
            {"company_name": regex},
            {"job_role": regex},
        ]

    docs = list(db.applications.find(query).sort("id", DESCENDING))
    return [_doc_to_application_out(db, d) for d in docs]


@router.post("", response_model=ApplicationOut, status_code=status.HTTP_201_CREATED)
def create_application(payload: ApplicationCreate) -> ApplicationOut:
    email = payload.email.strip().lower()
    if " " in email or "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Please enter a valid email address",
        )

    if payload.provide_company_name and not payload.company_name.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Please enter a company name or untick 'Provide Company Name'",
        )

    db = get_db()
    now = utc_now_iso()
    new_id = next_sequence(db, "applications")
    doc = {
        "id": new_id,
        "email": email,
        "company_name": payload.company_name.strip() if payload.provide_company_name else "",
        "has_manual_company": bool(payload.provide_company_name),
        "company_source": "manual" if payload.provide_company_name else "pending_gemini",
        "job_role": payload.job_role.strip(),
        "job_source": payload.job_source,
        "email_destination": payload.email_destination,
        "sender_name": payload.sender_name.strip(),
        "job_id": payload.job_id.strip(),
        "job_title": payload.job_title.strip(),
        "status": "queued",
        "template_id": None,
        "rendered_subject": "",
        "rendered_body": "",
        "error_message": "",
        "created_at": now,
        "updated_at": now,
        "sent_at": None,
    }
    db.applications.insert_one(doc)
    return _doc_to_application_out(db, doc)


@router.patch("/{app_id}", response_model=ApplicationOut)
def update_application(app_id: int, payload: ApplicationUpdate) -> ApplicationOut:
    db = get_db()
    existing = db.applications.find_one({"id": app_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Application not found")

    updates: dict = {}
    if payload.email is not None:
        updates["email"] = payload.email.strip().lower()
    if payload.company_name is not None:
        cleaned = payload.company_name.strip()
        updates["company_name"] = cleaned
        if cleaned:
            updates["has_manual_company"] = True
            updates["company_source"] = "manual"
    if payload.has_manual_company is not None:
        updates["has_manual_company"] = bool(payload.has_manual_company)
    if payload.company_source is not None:
        updates["company_source"] = payload.company_source
    if payload.job_role is not None:
        updates["job_role"] = payload.job_role.strip()
    if payload.job_source is not None:
        updates["job_source"] = payload.job_source
    if payload.email_destination is not None:
        updates["email_destination"] = payload.email_destination
    if payload.sender_name is not None:
        updates["sender_name"] = payload.sender_name.strip()
    if payload.job_id is not None:
        updates["job_id"] = payload.job_id.strip()
    if payload.job_title is not None:
        updates["job_title"] = payload.job_title.strip()
    if payload.status is not None:
        updates["status"] = payload.status
    if payload.template_id is not None:
        updates["template_id"] = payload.template_id

    if not updates:
        return _doc_to_application_out(db, existing)

    updates["updated_at"] = utc_now_iso()
    db.applications.update_one({"id": app_id}, {"$set": updates})
    updated = db.applications.find_one({"id": app_id})
    return _doc_to_application_out(db, updated)


@router.post("/{app_id}/requeue", response_model=ApplicationOut)
def requeue_application(app_id: int) -> ApplicationOut:
    db = get_db()
    doc = db.applications.find_one({"id": app_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Application not found")
    db.applications.update_one(
        {"id": app_id},
        {"$set": {"status": "queued", "error_message": "", "updated_at": utc_now_iso()}},
    )
    updated = db.applications.find_one({"id": app_id})
    return _doc_to_application_out(db, updated)


@router.post("/{app_id}/resend")
def resend_application(app_id: int) -> dict:
    db = get_db()
    doc = db.applications.find_one({"id": app_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Application not found")

    runtime = get_settings_map(db)
    sender_name = runtime["sender_name"]
    subject = str(doc.get("rendered_subject") or "").strip()
    body = str(doc.get("rendered_body") or "").strip()

    if not subject or not body:
        tmpl = None
        if doc.get("template_id") is not None:
            tmpl = db.templates.find_one({"id": doc["template_id"]})
        if tmpl is None:
            tmpl, has_rule = match_template_strict(
                db,
                doc["email_destination"],
                doc["job_role"],
                doc["job_source"],
            )
            if not has_rule:
                tmpl = None
        if tmpl is None:
            raise HTTPException(
                status_code=400,
                detail="Cannot resend: no rendered content or matching template rule",
            )
        effective_sender = str(doc.get("sender_name") or "").strip() or sender_name
        subject, body = render_template(
            tmpl["subject_template"],
            tmpl["body_template"],
            company_name=str(doc.get("company_name") or ""),
            job_role=doc["job_role"],
            job_source=doc["job_source"],
            email_destination=doc["email_destination"],
            sender_name=effective_sender,
            recipient_email=doc["email"],
            job_id=doc.get("job_id", ""),
            job_title=doc.get("job_title", ""),
            db=db,
        )

    ok, err, was_dry = send_single_email(
        db,
        to_email=doc["email"],
        subject=subject,
        body=body,
        sender_name_override=str(doc.get("sender_name") or "").strip() or None,
    )
    now = utc_now_iso()
    if not ok:
        db.applications.update_one(
            {"id": app_id},
            {"$set": {"error_message": err, "updated_at": now}},
        )
        raise HTTPException(status_code=400, detail=f"Resend failed: {err}")

    db.applications.update_one(
        {"id": app_id},
        {
            "$set": {
                "status": "sent",
                "rendered_subject": subject,
                "rendered_body": body,
                "error_message": "",
                "sent_at": now,
                "updated_at": now,
            }
        },
    )
    updated = db.applications.find_one({"id": app_id})
    return {
        "ok": True,
        "dry_run": was_dry,
        "message": (
            f"Simulated resend to {doc['email']} (Dry-Run Mode)"
            if was_dry
            else f"Resent email to {doc['email']}"
        ),
        "application": _doc_to_application_out(db, updated),
    }


@router.delete("/{app_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_application(app_id: int) -> None:
    db = get_db()
    res = db.applications.delete_one({"id": app_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Application not found")


@router.post("/proceed", response_model=ProceedResponse)
def proceed_queued_applications() -> ProceedResponse:
    """
    Runs Gemini company-name extraction for queued items without a manual company name,
    matches the configured email template per item, and returns everything for user verification.
    """
    db = get_db()
    queued_docs = list(db.applications.find({"status": "queued"}).sort("id", ASCENDING))
    runtime = get_settings_map(db)
    sender_name = runtime["sender_name"]

    review_items: list[ProceedReviewItem] = []
    resolved_count = 0
    unresolved_count = 0
    missing_rule_count = 0

    resume_warning = ""
    resume_url = runtime["resume_url"].strip()
    if resume_url:
        try:
            fetch_resume_from_url(resume_url)
        except ValueError as exc:
            resume_warning = str(exc)

    for doc in queued_docs:
        app_id = int(doc["id"])
        if doc.get("has_manual_company") and str(doc.get("company_name", "")).strip():
            suggested_company = str(doc["company_name"]).strip()
            extraction_status = "manual"
            extraction_reason = "Provided manually"
            resolved_count += 1
        else:
            company_name, g_status, reason = resolve_company_from_email(db, doc["email"])
            now = utc_now_iso()
            if g_status == "found":
                suggested_company = company_name
                extraction_status = "found"
                extraction_reason = reason
                resolved_count += 1
                db.applications.update_one(
                    {"id": app_id},
                    {
                        "$set": {
                            "company_name": suggested_company,
                            "company_source": "gemini",
                            "updated_at": now,
                        }
                    },
                )
            else:
                suggested_company = ""
                extraction_status = "not_found"
                extraction_reason = reason
                unresolved_count += 1
                db.applications.update_one(
                    {"id": app_id},
                    {
                        "$set": {
                            "company_name": "",
                            "company_source": "not_found",
                            "updated_at": now,
                        }
                    },
                )

        fresh_doc = db.applications.find_one({"id": app_id})
        tmpl, has_rule = match_template_strict(
            db,
            fresh_doc["email_destination"],
            fresh_doc["job_role"],
            fresh_doc["job_source"],
        )
        if not has_rule:
            missing_rule_count += 1
            preview_subject = "(No matching template rule)"
            preview_body = (
                "No template rule exists for this Email Destination + Job Source combination. "
                "It will be scheduled for the next batch unless you select a template or create a rule."
            )
            matched_id = None
            matched_name = "No Matching Rule"
        elif tmpl:
            effective_sender = str(fresh_doc.get("sender_name") or "").strip() or sender_name
            preview_subject, preview_body = render_template(
                tmpl["subject_template"],
                tmpl["body_template"],
                company_name=suggested_company,
                job_role=fresh_doc["job_role"],
                job_source=fresh_doc["job_source"],
                email_destination=fresh_doc["email_destination"],
                sender_name=effective_sender,
                recipient_email=fresh_doc["email"],
                job_id=fresh_doc.get("job_id", ""),
                job_title=fresh_doc.get("job_title", ""),
                db=db,
            )
            matched_id = int(tmpl["id"])
            matched_name = tmpl["name"]
        else:
            preview_subject = f"Application for {fresh_doc['job_role']}"
            preview_body = "No email template configured."
            matched_id = None
            matched_name = "None"

        review_items.append(
            ProceedReviewItem(
                application=_doc_to_application_out(db, fresh_doc),
                suggested_company_name=suggested_company,
                extraction_status=extraction_status,
                extraction_reason=extraction_reason,
                has_matching_rule=has_rule,
                matched_template_id=matched_id,
                matched_template_name=matched_name,
                preview_subject=preview_subject,
                preview_body=preview_body,
            )
        )

    return ProceedResponse(
        items=review_items,
        total_queued=len(review_items),
        resolved_count=resolved_count,
        unresolved_count=unresolved_count,
        missing_rule_count=missing_rule_count,
        resume_warning=resume_warning,
    )


@router.post("/send-batch", response_model=BatchSendResponse)
def send_batch(payload: BatchSendRequest) -> BatchSendResponse:
    if not payload.decisions:
        raise HTTPException(status_code=400, detail="No applications selected")

    db = get_db()
    runtime = get_settings_map(db)
    sender_name = runtime["sender_name"]
    dry_run = runtime["dry_run"].lower() == "true"
    delay_seconds = max(0.0, float(runtime["send_delay_seconds"] or 0.0))
    resume_url = runtime["resume_url"].strip()

    cached_resume: tuple[bytes, str] | None = None
    if not dry_run and resume_url and any(d.action == "approve" for d in payload.decisions):
        try:
            cached_resume = fetch_resume_from_url(resume_url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    sent_count = 0
    failed_count = 0
    flagged_count = 0
    results: list[BatchSendResultItem] = []
    batch_items: list[dict] = []

    approve_indices = [
        idx for idx, d in enumerate(payload.decisions) if d.action == "approve"
    ]
    last_approve_idx = approve_indices[-1] if approve_indices else -1

    for idx, decision in enumerate(payload.decisions):
        doc = db.applications.find_one({"id": decision.id})
        if not doc or doc.get("status") == "sent":
            continue

        now = utc_now_iso()
        edited_company = (
            decision.company_name.strip()
            if decision.company_name is not None
            else str(doc.get("company_name", "")).strip()
        )

        if decision.action == "flag":
            db.applications.update_one(
                {"id": doc["id"]},
                {
                    "$set": {
                        "status": "flagged",
                        "company_name": edited_company,
                        "updated_at": now,
                    }
                },
            )
            flagged_count += 1
            results.append(
                BatchSendResultItem(
                    id=int(doc["id"]),
                    email=doc["email"],
                    company_name=edited_company,
                    status="flagged",
                )
            )
            batch_items.append(
                {
                    "id": int(doc["id"]),
                    "email": doc["email"],
                    "company_name": edited_company,
                    "job_role": doc.get("job_role", ""),
                    "email_destination": doc.get("email_destination", ""),
                    "job_source": doc.get("job_source", ""),
                    "template_name": "",
                    "status": "flagged",
                    "error_message": "",
                }
            )
            continue

        company_source = doc.get("company_source", "pending_gemini")
        has_manual = bool(doc.get("has_manual_company", False))
        if (
            decision.company_name is not None
            and edited_company != str(doc.get("company_name", "")).strip()
            and edited_company
        ):
            company_source = "manual"
            has_manual = True

        tmpl = None
        if decision.template_id is not None:
            tmpl = db.templates.find_one({"id": decision.template_id})
        if tmpl is None:
            tmpl, has_rule = match_template_strict(
                db,
                doc["email_destination"],
                doc["job_role"],
                doc["job_source"],
            )
            if not has_rule:
                tmpl = None

        if tmpl is None:
            # No matching template rule -> automatically schedule for next batch (flagged)
            db.applications.update_one(
                {"id": doc["id"]},
                {
                    "$set": {
                        "status": "flagged",
                        "company_name": edited_company,
                        "error_message": "Scheduled for next batch: no matching template rule",
                        "updated_at": now,
                    }
                },
            )
            flagged_count += 1
            err_msg = "No matching template rule — scheduled for next batch"
            results.append(
                BatchSendResultItem(
                    id=int(doc["id"]),
                    email=doc["email"],
                    company_name=edited_company,
                    status="flagged",
                    error_message=err_msg,
                )
            )
            batch_items.append(
                {
                    "id": int(doc["id"]),
                    "email": doc["email"],
                    "company_name": edited_company,
                    "job_role": doc.get("job_role", ""),
                    "email_destination": doc.get("email_destination", ""),
                    "job_source": doc.get("job_source", ""),
                    "template_name": "",
                    "status": "flagged",
                    "error_message": err_msg,
                }
            )
            continue

        effective_sender = str(doc.get("sender_name") or "").strip() or sender_name
        subject, body = render_template(
            tmpl["subject_template"],
            tmpl["body_template"],
            company_name=edited_company,
            job_role=doc["job_role"],
            job_source=doc["job_source"],
            email_destination=doc["email_destination"],
            sender_name=effective_sender,
            recipient_email=doc["email"],
            job_id=doc.get("job_id", ""),
            job_title=doc.get("job_title", ""),
            db=db,
        )

        db.applications.update_one(
            {"id": doc["id"]},
            {
                "$set": {
                    "status": "sending",
                    "company_name": edited_company,
                    "has_manual_company": has_manual,
                    "company_source": company_source,
                    "template_id": tmpl["id"],
                    "rendered_subject": subject,
                    "rendered_body": body,
                    "updated_at": now,
                }
            },
        )

        ok, err, was_dry = send_single_email(
            db,
            to_email=doc["email"],
            subject=subject,
            body=body,
            cached_resume=cached_resume,
            sender_name_override=str(doc.get("sender_name") or "").strip() or None,
        )
        dry_run = dry_run or was_dry
        done_at = utc_now_iso()

        if ok:
            db.applications.update_one(
                {"id": doc["id"]},
                {
                    "$set": {
                        "status": "sent",
                        "error_message": "",
                        "sent_at": done_at,
                        "updated_at": done_at,
                    }
                },
            )
            sent_count += 1
            results.append(
                BatchSendResultItem(
                    id=int(doc["id"]),
                    email=doc["email"],
                    company_name=edited_company,
                    status="sent",
                )
            )
            batch_items.append(
                {
                    "id": int(doc["id"]),
                    "email": doc["email"],
                    "company_name": edited_company,
                    "job_role": doc.get("job_role", ""),
                    "email_destination": doc.get("email_destination", ""),
                    "job_source": doc.get("job_source", ""),
                    "template_name": tmpl.get("name", ""),
                    "status": "sent",
                    "error_message": "",
                }
            )
        else:
            db.applications.update_one(
                {"id": doc["id"]},
                {
                    "$set": {
                        "status": "failed",
                        "error_message": err,
                        "updated_at": done_at,
                    }
                },
            )
            failed_count += 1
            results.append(
                BatchSendResultItem(
                    id=int(doc["id"]),
                    email=doc["email"],
                    company_name=edited_company,
                    status="failed",
                    error_message=err,
                )
            )
            batch_items.append(
                {
                    "id": int(doc["id"]),
                    "email": doc["email"],
                    "company_name": edited_company,
                    "job_role": doc.get("job_role", ""),
                    "email_destination": doc.get("email_destination", ""),
                    "job_source": doc.get("job_source", ""),
                    "template_name": tmpl.get("name", ""),
                    "status": "failed",
                    "error_message": err,
                }
            )

        if not dry_run and delay_seconds > 0 and idx < last_approve_idx:
            time.sleep(min(delay_seconds, 10.0))

    batch_id: int | None = None
    if batch_items:
        batch_id = next_sequence(db, "batches")
        db.batches.insert_one(
            {
                "id": batch_id,
                "created_at": utc_now_iso(),
                "dry_run": bool(dry_run),
                "total_count": len(batch_items),
                "sent_count": sent_count,
                "failed_count": failed_count,
                "flagged_count": flagged_count,
                "items": batch_items,
            }
        )

    return BatchSendResponse(
        batch_id=batch_id,
        sent_count=sent_count,
        failed_count=failed_count,
        flagged_count=flagged_count,
        dry_run=dry_run,
        results=results,
    )


@batches_router.get("", response_model=list[BatchOut])
def list_batches(
    mode: str = Query(default="all"),
    outcome: str = Query(default="all"),
    search: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
) -> list[BatchOut]:
    db = get_db()
    query: dict = {}

    if mode == "live":
        query["dry_run"] = False
    elif mode == "dry_run":
        query["dry_run"] = True

    if outcome == "all_sent":
        query["sent_count"] = {"$gt": 0}
        query["failed_count"] = 0
        query["flagged_count"] = 0
    elif outcome == "has_sent":
        query["sent_count"] = {"$gt": 0}
    elif outcome == "has_failed":
        query["failed_count"] = {"$gt": 0}
    elif outcome == "has_flagged":
        query["flagged_count"] = {"$gt": 0}

    docs = list(db.batches.find(query).sort("id", DESCENDING))

    q_search = search.strip().lower() if search and search.strip() else ""
    d_from = date_from.strip() if date_from and date_from.strip() else ""
    d_to = date_to.strip() if date_to and date_to.strip() else ""

    out: list[BatchOut] = []
    for doc in docs:
        created_at = str(doc.get("created_at", ""))
        created_date = created_at[:10]
        if d_from and created_date < d_from:
            continue
        if d_to and created_date > d_to:
            continue

        items = doc.get("items", [])
        if q_search:
            batch_id_str = str(doc.get("id", ""))
            matches_batch_id = q_search == batch_id_str or q_search == f"#{batch_id_str}"
            matches_item = any(
                q_search in str(it.get("email", "")).lower()
                or q_search in str(it.get("company_name", "")).lower()
                or q_search in str(it.get("job_role", "")).lower()
                for it in items
            )
            if not matches_batch_id and not matches_item:
                continue

        out.append(
            BatchOut(
                id=int(doc["id"]),
                created_at=created_at,
                dry_run=bool(doc.get("dry_run", False)),
                total_count=int(doc.get("total_count", len(items))),
                sent_count=int(doc.get("sent_count", 0)),
                failed_count=int(doc.get("failed_count", 0)),
                flagged_count=int(doc.get("flagged_count", 0)),
                items=[BatchItemOut(**it) for it in items],
            )
        )

    return out
