from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import mongomock
import pytest

from app.config import settings
from app.database import init_db, next_sequence, set_db_override, utc_now_iso
from app.main import app


def _seed_test_fixtures(db) -> None:
    now = utc_now_iso()
    for key, label in [("hr", "HR / Recruiter"), ("employee", "Employee"), ("random_person", "Random Person")]:
        db.email_destinations.insert_one(
            {"id": next_sequence(db, "email_destinations"), "key": key, "label": label, "is_active": True, "created_at": now}
        )
    for key, label in [("linkedin", "LinkedIn"), ("not_certain", "Not Certain")]:
        db.job_sources.insert_one(
            {"id": next_sequence(db, "job_sources"), "key": key, "label": label, "is_active": True, "created_at": now}
        )
    for role in ["Software Engineer", "Backend Developer", "Frontend Developer", "Python Developer"]:
        db.job_roles.insert_one(
            {"id": next_sequence(db, "job_roles"), "name": role, "is_active": True, "created_at": now}
        )
    templates = [
        ("HR — LinkedIn", "Application for {{job_role}} at {{company_name}}", "Hi Hiring Team at {{company_name}}, applying for {{job_role}}.", ("hr", "any", "linkedin", 20)),
        ("HR — General", "Interest in {{job_role}} at {{company_name}}", "Hi Hiring Team at {{company_name}}, interested in {{job_role}}.", ("hr", "any", "any", 10)),
        ("Employee — LinkedIn", "Question about {{job_role}} at {{company_name}}", "Hi there at {{company_name}}, regarding {{job_role}}.", ("employee", "any", "linkedin", 20)),
        ("Employee — General", "Reaching out about {{job_role}} at {{company_name}}", "Hi there at {{company_name}}, exploring {{job_role}}.", ("employee", "any", "any", 10)),
    ]
    for name, subj, body, (dest, role, source, priority) in templates:
        tmpl_id = next_sequence(db, "templates")
        db.templates.insert_one({"id": tmpl_id, "name": name, "subject_template": subj, "body_template": body, "created_at": now, "updated_at": now})
        db.template_rules.insert_one({"id": next_sequence(db, "template_rules"), "email_destination": dest, "job_role": role, "job_source": source, "template_id": tmpl_id, "priority": priority, "created_at": now})


@pytest.fixture()
def client(tmp_path: Path):
    mock_client = mongomock.MongoClient()
    mock_db = mock_client["test_email_automation"]

    old_resume_dir = settings.resume_dir
    old_delay = settings.send_delay_seconds

    settings.resume_dir = str(tmp_path / "resumes")
    settings.send_delay_seconds = 0.0

    set_db_override(mock_db)
    init_db(mock_db)
    _seed_test_fixtures(mock_db)

    with TestClient(app) as tc:
        yield tc

    set_db_override(None)
    mock_client.close()
    settings.resume_dir = old_resume_dir
    settings.send_delay_seconds = old_delay


def get_admin_headers(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/auth/login",
        json={
            "username": settings.admin_username,
            "password": settings.admin_password,
        },
    )
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_admin_auth_required_for_config(client: TestClient):
    assert client.get("/api/admin/templates").status_code == 401
    assert client.get("/api/admin/rules").status_code == 401
    assert client.get("/api/admin/settings").status_code == 401

    headers = get_admin_headers(client)
    assert client.get("/api/admin/templates", headers=headers).status_code == 200
    assert client.get("/api/admin/rules", headers=headers).status_code == 200
    assert client.get("/api/admin/settings", headers=headers).status_code == 200


def test_template_rule_specificity_and_admin_configuration(client: TestClient):
    headers = get_admin_headers(client)

    t_resp = client.post(
        "/api/admin/templates",
        headers=headers,
        json={
            "name": "Backend HR LinkedIn Custom",
            "subject_template": "Backend Role at {{company_name}} - {{job_source}}",
            "body_template": "Hello {{company_name}} HR, applying for {{job_role}}.",
        },
    )
    assert t_resp.status_code == 201
    tmpl_id = t_resp.json()["id"]

    r_resp = client.post(
        "/api/admin/rules",
        headers=headers,
        json={
            "email_destination": "hr",
            "job_role": "Backend Developer",
            "job_source": "linkedin",
            "template_id": tmpl_id,
            "priority": 50,
        },
    )
    assert r_resp.status_code == 201

    preview = client.post(
        "/api/admin/rules/preview",
        headers=headers,
        json={
            "email_destination": "hr",
            "job_role": "Backend Developer",
            "job_source": "linkedin",
            "company_name": "Stripe",
        },
    )
    assert preview.status_code == 200
    data = preview.json()
    assert data["template_name"] == "Backend HR LinkedIn Custom"
    assert data["subject"] == "Backend Role at Stripe - LinkedIn"
    assert "Backend Developer" in data["body"]


def test_proceed_gemini_review_flag_and_send_batch(client: TestClient):
    r1 = client.post(
        "/api/applications",
        json={
            "email": "talent@acme.io",
            "provide_company_name": True,
            "company_name": "Acme Inc",
            "job_role": "Backend Developer",
            "job_source": "linkedin",
            "email_destination": "hr",
        },
    )
    assert r1.status_code == 201
    id1 = r1.json()["id"]

    r2 = client.post(
        "/api/applications",
        json={
            "email": "careers@razorpay.com",
            "provide_company_name": False,
            "company_name": "",
            "job_role": "Python Developer",
            "job_source": "not_certain",
            "email_destination": "hr",
        },
    )
    assert r2.status_code == 201
    id2 = r2.json()["id"]

    r3 = client.post(
        "/api/applications",
        json={
            "email": "someone.recruiter@gmail.com",
            "provide_company_name": False,
            "company_name": "",
            "job_role": "Software Engineer",
            "job_source": "linkedin",
            "email_destination": "employee",
        },
    )
    assert r3.status_code == 201
    id3 = r3.json()["id"]

    def fake_resolve(db, email: str):
        if email.endswith("@razorpay.com"):
            return "Razorpay", "found", "Mocked Gemini match"
        return "", "not_found", "Personal domain (@gmail.com)"

    with patch("app.routers.applications.resolve_company_from_email", side_effect=fake_resolve):
        proceed_resp = client.post("/api/applications/proceed")
    assert proceed_resp.status_code == 200
    pdata = proceed_resp.json()
    assert pdata["total_queued"] == 3
    assert pdata["resolved_count"] == 2
    assert pdata["unresolved_count"] == 1

    by_id = {item["application"]["id"]: item for item in pdata["items"]}
    assert by_id[id1]["suggested_company_name"] == "Acme Inc"
    assert by_id[id1]["extraction_status"] == "manual"
    assert by_id[id2]["suggested_company_name"] == "Razorpay"
    assert by_id[id2]["extraction_status"] == "found"
    assert by_id[id3]["extraction_status"] == "not_found"

    send_resp = client.post(
        "/api/applications/send-batch",
        json={
            "decisions": [
                {"id": id1, "action": "approve", "company_name": "Acme Inc"},
                {"id": id2, "action": "approve", "company_name": "Razorpay"},
                {"id": id3, "action": "flag", "company_name": ""},
            ]
        },
    )
    assert send_resp.status_code == 200
    sdata = send_resp.json()
    assert sdata["sent_count"] == 2
    assert sdata["flagged_count"] == 1
    assert sdata["failed_count"] == 0

    stats = client.get("/api/stats").json()
    assert stats["total_sent"] == 2
    assert stats["unique_companies_applied"] == 2
    assert stats["flagged_count"] == 1
    assert stats["queued_count"] == 0

    upd = client.patch(
        f"/api/applications/{id3}",
        json={"company_name": "Startup X", "status": "queued"},
    )
    assert upd.status_code == 200
    assert upd.json()["company_name"] == "Startup X"
    assert upd.json()["status"] == "queued"


def test_resume_link_setting_and_download_verification(client: TestClient):
    from app.services.resume_service import normalize_resume_url

    assert (
        normalize_resume_url("https://drive.google.com/file/d/1AbCDefG/view?usp=sharing")
        == "https://drive.google.com/uc?export=download&id=1AbCDefG"
    )
    assert (
        normalize_resume_url("https://www.dropbox.com/s/xyz/cv.pdf?dl=0")
        == "https://www.dropbox.com/s/xyz/cv.pdf?dl=1"
    )

    headers = get_admin_headers(client)
    with patch(
        "app.routers.settings.fetch_resume_from_url",
        return_value=(b"%PDF-1.4 mock-resume-content", "vansh-resume.pdf"),
    ):
        put_resp = client.put(
            "/api/admin/settings",
            headers=headers,
            json={"resume_url": "https://example.com/vansh-resume.pdf"},
        )
        assert put_resp.status_code == 200
        assert put_resp.json()["resume_url"] == "https://example.com/vansh-resume.pdf"

        test_resp = client.post("/api/admin/settings/test-resume", headers=headers)
        assert test_resp.status_code == 200
        assert test_resp.json()["filename"] == "vansh-resume.pdf"

    assert client.get("/").status_code == 200
    assert client.get("/favicon.ico").status_code == 204


def test_custom_options_and_company_type_placeholder(client: TestClient):
    headers = get_admin_headers(client)

    dest = client.post(
        "/api/admin/destinations",
        headers=headers,
        json={"label": "Founder / CEO"},
    )
    assert dest.status_code == 201
    dest_key = dest.json()["key"]

    src = client.post(
        "/api/admin/sources",
        headers=headers,
        json={"label": "Wellfound"},
    )
    assert src.status_code == 201
    src_key = src.json()["key"]

    tmpl = client.post(
        "/api/admin/templates",
        headers=headers,
        json={
            "name": "Founder Wellfound Template",
            "subject_template": "{{company_type}} for {{company_name}} ({{job_source}})",
            "body_template": "Hi {{recipient_type}}, applying for {{company_type}} at {{company_name}}.",
        },
    )
    assert tmpl.status_code == 201
    tmpl_id = tmpl.json()["id"]

    rule = client.post(
        "/api/admin/rules",
        headers=headers,
        json={
            "email_destination": dest_key,
            "job_role": "any",
            "job_source": src_key,
            "template_id": tmpl_id,
            "priority": 30,
        },
    )
    assert rule.status_code == 201

    preview = client.post(
        "/api/admin/rules/preview",
        headers=headers,
        json={
            "email_destination": dest_key,
            "job_role": "AI / ML Engineer",
            "job_source": src_key,
            "company_name": "OpenAI",
            "template_id": tmpl_id,
        },
    )
    assert preview.status_code == 200
    pdata = preview.json()
    assert pdata["subject"] == "AI / ML Engineer for OpenAI (Wellfound)"
    assert pdata["body"] == "Hi Founder / CEO, applying for AI / ML Engineer at OpenAI."


def test_optional_queue_sender_name_behavior(client: TestClient):
    headers = get_admin_headers(client)

    # Template WITH {{sender_name}}
    t1 = client.post(
        "/api/admin/templates",
        headers=headers,
        json={
            "name": "With Sender",
            "subject_template": "Hello {{company_name}}",
            "body_template": "Regards, {{sender_name}}",
        },
    ).json()["id"]

    # Template WITHOUT {{sender_name}}
    t2 = client.post(
        "/api/admin/templates",
        headers=headers,
        json={
            "name": "Without Sender",
            "subject_template": "Hello {{company_name}}",
            "body_template": "Plain outreach body.",
        },
    ).json()["id"]

    r1 = client.post(
        "/api/applications",
        json={
            "email": "a@stripe.com",
            "provide_company_name": True,
            "company_name": "Stripe",
            "job_role": "Backend Developer",
            "job_source": "linkedin",
            "email_destination": "hr",
            "sender_name": "Vansh K.",
        },
    )
    assert r1.status_code == 201
    id1 = r1.json()["id"]

    r2 = client.post(
        "/api/applications",
        json={
            "email": "b@stripe.com",
            "provide_company_name": True,
            "company_name": "Stripe",
            "job_role": "Backend Developer",
            "job_source": "linkedin",
            "email_destination": "hr",
            "sender_name": "Ignored Name",
        },
    )
    assert r2.status_code == 201
    id2 = r2.json()["id"]

    send_resp = client.post(
        "/api/applications/send-batch",
        json={
            "decisions": [
                {"id": id1, "action": "approve", "company_name": "Stripe", "template_id": t1},
                {"id": id2, "action": "approve", "company_name": "Stripe", "template_id": t2},
            ]
        },
    )
    assert send_resp.status_code == 200

    apps = {a["id"]: a for a in client.get("/api/applications?status=sent").json()}
    assert apps[id1]["rendered_body"] == "Regards, Vansh K."
    assert apps[id2]["rendered_body"] == "Plain outreach body."


def test_conditional_job_id_and_job_title_removal(client: TestClient):
    headers = get_admin_headers(client)

    tmpl_id = client.post(
        "/api/admin/templates",
        headers=headers,
        json={
            "name": "Job ID and Title Template",
            "subject_template": "Applying to {{company_name}}",
            "body_template": (
                "Hello,\n\n"
                "Job id : {{job_id}}\n"
                "Job title : {{job_title}}\n\n"
                "Please find my resume attached."
            ),
        },
    ).json()["id"]

    client.post(
        "/api/admin/rules",
        headers=headers,
        json={
            "email_destination": "hr",
            "job_role": "any",
            "job_source": "linkedin",
            "template_id": tmpl_id,
            "priority": 99,
        },
    )

    vars_resp = client.get(
        "/api/templates/match-variables",
        params={
            "email_destination": "hr",
            "job_role": "Backend Developer",
            "job_source": "linkedin",
        },
    )
    assert vars_resp.status_code == 200
    assert vars_resp.json()["has_job_id"] is True
    assert vars_resp.json()["has_job_title"] is True

    # 1. With both job_id and job_title provided
    a1 = client.post(
        "/api/applications",
        json={
            "email": "one@stripe.com",
            "provide_company_name": True,
            "company_name": "Stripe",
            "job_role": "Backend Developer",
            "job_source": "linkedin",
            "email_destination": "hr",
            "job_id": "REQ-555",
            "job_title": "Staff Engineer",
        },
    ).json()["id"]

    # 2. Without job_id or job_title -> both "Job id :" and "Job title :" keys must be removed
    a2 = client.post(
        "/api/applications",
        json={
            "email": "two@stripe.com",
            "provide_company_name": True,
            "company_name": "Stripe",
            "job_role": "Backend Developer",
            "job_source": "linkedin",
            "email_destination": "hr",
            "job_id": "",
            "job_title": "",
        },
    ).json()["id"]

    client.post(
        "/api/applications/send-batch",
        json={
            "decisions": [
                {"id": a1, "action": "approve", "company_name": "Stripe", "template_id": tmpl_id},
                {"id": a2, "action": "approve", "company_name": "Stripe", "template_id": tmpl_id},
            ]
        },
    )

    apps = {a["id"]: a for a in client.get("/api/applications?status=sent").json()}
    assert "Job id : REQ-555" in apps[a1]["rendered_body"]
    assert "Job title : Staff Engineer" in apps[a1]["rendered_body"]

    assert "Job id" not in apps[a2]["rendered_body"]
    assert "Job title" not in apps[a2]["rendered_body"]
    assert "Please find my resume attached." in apps[a2]["rendered_body"]


def test_edge_cases_invalid_resume_folder_and_missing_rule_next_batch(client: TestClient):
    headers = get_admin_headers(client)

    # 1. Google Drive folder link must be rejected immediately on save
    bad_save = client.put(
        "/api/admin/settings",
        headers=headers,
        json={"resume_url": "https://drive.google.com/drive/folders/1AYBZNCZ8MXx6cg1YBG589eXp0qXUWI3K"},
    )
    assert bad_save.status_code == 400
    assert "folder link" in bad_save.json()["detail"].lower()

    # 2. Add custom destination with NO template rule configured
    dest_key = client.post(
        "/api/admin/destinations",
        headers=headers,
        json={"label": "Campus Recruiter"},
    ).json()["key"]

    app_resp = client.post(
        "/api/applications",
        json={
            "email": "campus@stripe.com",
            "provide_company_name": True,
            "company_name": "Stripe",
            "job_role": "Backend Developer",
            "job_source": "linkedin",
            "email_destination": dest_key,
        },
    )
    assert app_resp.status_code == 201
    assert app_resp.json()["missing_rule_warning"] is True
    app_id = app_resp.json()["id"]

    # 3. Proceed flags missing_rule_count and marks has_matching_rule=False
    proc = client.post("/api/applications/proceed")
    assert proc.status_code == 200
    pdata = proc.json()
    assert pdata["missing_rule_count"] == 1
    assert pdata["items"][0]["has_matching_rule"] is False

    # 4. Even if approved without a rule/template, send-batch schedules it for next batch (flagged)
    batch = client.post(
        "/api/applications/send-batch",
        json={"decisions": [{"id": app_id, "action": "approve", "company_name": "Stripe"}]},
    )
    assert batch.status_code == 200
    bdata = batch.json()
    assert bdata["sent_count"] == 0
    assert bdata["flagged_count"] == 1
    assert bdata["results"][0]["status"] == "flagged"


def test_resend_history_item(client: TestClient):
    r = client.post(
        "/api/applications",
        json={
            "email": "resend@stripe.com",
            "provide_company_name": True,
            "company_name": "Stripe",
            "job_role": "Backend Developer",
            "job_source": "linkedin",
            "email_destination": "hr",
        },
    )
    app_id = r.json()["id"]

    client.post(
        "/api/applications/send-batch",
        json={"decisions": [{"id": app_id, "action": "approve", "company_name": "Stripe"}]},
    )

    resend_resp = client.post(f"/api/applications/{app_id}/resend")
    assert resend_resp.status_code == 200
    assert resend_resp.json()["ok"] is True
    assert resend_resp.json()["application"]["status"] == "sent"


def test_admin_stored_hashed_in_db_and_change_password(client: TestClient):
    from app.database import get_db

    db = get_db()
    admin_doc = db.admins.find_one({"username": settings.admin_username})
    assert admin_doc is not None
    assert admin_doc["password_hash"].startswith("pbkdf2_sha256$")
    assert settings.admin_password not in admin_doc["password_hash"]

    headers = get_admin_headers(client)
    chg = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={
            "current_password": settings.admin_password,
            "new_password": "new-strong-password",
        },
    )
    assert chg.status_code == 200

    # Old password fails, new password succeeds
    assert (
        client.post(
            "/api/auth/login",
            json={"username": settings.admin_username, "password": settings.admin_password},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/login",
            json={"username": settings.admin_username, "password": "new-strong-password"},
        ).status_code
        == 200
    )


def test_batches_history_filtering_and_delete_sent_email(client: TestClient):
    r1 = client.post(
        "/api/applications",
        json={
            "email": "jobs@vercel.com",
            "provide_company_name": True,
            "company_name": "Vercel",
            "job_role": "Frontend Developer",
            "job_source": "linkedin",
            "email_destination": "hr",
        },
    )
    r2 = client.post(
        "/api/applications",
        json={
            "email": "unknown@gmail.com",
            "provide_company_name": False,
            "company_name": "",
            "job_role": "Backend Developer",
            "job_source": "not_certain",
            "email_destination": "employee",
        },
    )
    id1 = r1.json()["id"]
    id2 = r2.json()["id"]

    # Send batch 1: id1 approved (dry-run), id2 flagged
    b1 = client.post(
        "/api/applications/send-batch",
        json={
            "decisions": [
                {"id": id1, "action": "approve", "company_name": "Vercel"},
                {"id": id2, "action": "flag", "company_name": ""},
            ]
        },
    )
    assert b1.status_code == 200
    b1_data = b1.json()
    assert b1_data["batch_id"] is not None
    assert b1_data["sent_count"] == 1
    assert b1_data["flagged_count"] == 1

    # List all batches
    all_batches = client.get("/api/batches").json()
    assert len(all_batches) == 1
    assert all_batches[0]["id"] == b1_data["batch_id"]
    assert all_batches[0]["total_count"] == 2
    assert len(all_batches[0]["items"]) == 2

    # Filter by mode & outcome & search
    assert len(client.get("/api/batches?mode=dry_run").json()) == 1
    assert len(client.get("/api/batches?mode=live").json()) == 0
    assert len(client.get("/api/batches?outcome=has_flagged").json()) == 1
    assert len(client.get("/api/batches?outcome=all_sent").json()) == 0
    assert len(client.get("/api/batches?search=vercel").json()) == 1
    assert len(client.get("/api/batches?search=nonexistent").json()) == 0

    # Delete the sent email and verify it's removed from applications
    del_resp = client.delete(f"/api/applications/{id1}")
    assert del_resp.status_code == 204
    remaining_ids = [a["id"] for a in client.get("/api/applications").json()]
    assert id1 not in remaining_ids
    assert id2 in remaining_ids


def test_gmail_oauth2_settings_and_https_send(client: TestClient):
    headers = get_admin_headers(client)

    upd = client.put(
        "/api/admin/settings",
        headers=headers,
        json={
            "dry_run": False,
            "gmail_client_id": "test-client-id.apps.googleusercontent.com",
            "gmail_client_secret": "GOCSPX-test-secret",
            "gmail_refresh_token": "1//test-refresh-token",
        },
    )
    assert upd.status_code == 200
    cfg = upd.json()
    assert cfg["gmail_client_id"] == "test-client-id.apps.googleusercontent.com"
    assert cfg["has_gmail_client_secret"] is True
    assert cfg["has_gmail_refresh_token"] is True
    assert "gmail_client_secret" not in cfg
    assert "gmail_refresh_token" not in cfg

    r = client.post(
        "/api/applications",
        json={
            "email": "hr@google.com",
            "provide_company_name": True,
            "company_name": "Google",
            "job_role": "Backend Developer",
            "job_source": "linkedin",
            "email_destination": "hr",
        },
    )
    app_id = r.json()["id"]

    calls = []

    class FakeResp:
        def __init__(self, status_code: int, data: dict):
            self.status_code = status_code
            self._data = data
            self.text = str(data)

        def json(self):
            return self._data

    def fake_httpx_post(url: str, **kwargs):
        calls.append((url, kwargs))
        if "oauth2.googleapis.com/token" in url:
            return FakeResp(200, {"access_token": "ya29.fake-access-token"})
        if "gmail.googleapis.com/gmail/v1/users/me/messages/send" in url:
            return FakeResp(200, {"id": "msg-123"})
        raise AssertionError(f"Unexpected URL: {url}")

    with patch("app.services.email_service.httpx.post", side_effect=fake_httpx_post):
        test_login = client.post("/api/admin/settings/test-smtp", headers=headers)
        assert test_login.status_code == 200
        assert "OAuth2" in test_login.json()["message"]

        send_resp = client.post(
            "/api/applications/send-batch",
            json={"decisions": [{"id": app_id, "action": "approve", "company_name": "Google"}]},
        )
        assert send_resp.status_code == 200
        data = send_resp.json()
        assert data["sent_count"] == 1
        assert data["dry_run"] is False
        assert any("gmail.googleapis.com" in url for url, _ in calls)
