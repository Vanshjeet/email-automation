from typing import Literal
from pydantic import BaseModel, Field


JobSource = str
EmailDestination = str
ApplicationStatus = Literal["queued", "flagged", "sending", "sent", "failed"]
CompanySource = Literal["manual", "pending_gemini", "gemini", "not_found"]


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=6, max_length=128)


class ApplicationCreate(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    provide_company_name: bool = False
    company_name: str = ""
    job_role: str = Field(min_length=1, max_length=120)
    job_source: JobSource
    email_destination: EmailDestination
    sender_name: str = ""
    job_id: str = ""
    job_title: str = ""


class ApplicationUpdate(BaseModel):
    email: str | None = None
    company_name: str | None = None
    has_manual_company: bool | None = None
    company_source: CompanySource | None = None
    job_role: str | None = None
    job_source: JobSource | None = None
    email_destination: EmailDestination | None = None
    sender_name: str | None = None
    job_id: str | None = None
    job_title: str | None = None
    status: ApplicationStatus | None = None
    template_id: int | None = None


class ApplicationOut(BaseModel):
    id: int
    email: str
    company_name: str
    has_manual_company: bool
    company_source: str
    job_role: str
    job_source: str
    email_destination: str
    sender_name: str = ""
    job_id: str = ""
    job_title: str = ""
    status: str
    template_id: int | None
    template_name: str | None = None
    rendered_subject: str
    rendered_body: str
    error_message: str
    created_at: str
    updated_at: str
    sent_at: str | None
    duplicate_warning: bool = False
    missing_rule_warning: bool = False


class ProceedReviewItem(BaseModel):
    application: ApplicationOut
    suggested_company_name: str
    extraction_status: Literal["manual", "found", "not_found"]
    extraction_reason: str
    has_matching_rule: bool = True
    matched_template_id: int | None
    matched_template_name: str
    preview_subject: str
    preview_body: str


class ProceedResponse(BaseModel):
    items: list[ProceedReviewItem]
    total_queued: int
    resolved_count: int
    unresolved_count: int
    missing_rule_count: int = 0
    resume_warning: str = ""


class BatchDecisionItem(BaseModel):
    id: int
    action: Literal["approve", "flag"]
    company_name: str | None = None
    template_id: int | None = None


class BatchSendRequest(BaseModel):
    decisions: list[BatchDecisionItem]


class BatchSendResultItem(BaseModel):
    id: int
    email: str
    company_name: str
    status: Literal["sent", "failed", "flagged"]
    error_message: str = ""


class BatchSendResponse(BaseModel):
    batch_id: int | None = None
    sent_count: int
    failed_count: int
    flagged_count: int
    dry_run: bool
    results: list[BatchSendResultItem]


class BatchItemOut(BaseModel):
    id: int
    email: str
    company_name: str
    job_role: str = ""
    email_destination: str = ""
    job_source: str = ""
    template_name: str = ""
    status: Literal["sent", "failed", "flagged"]
    error_message: str = ""


class BatchOut(BaseModel):
    id: int
    created_at: str
    dry_run: bool
    total_count: int
    sent_count: int
    failed_count: int
    flagged_count: int
    items: list[BatchItemOut]


class TemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    subject_template: str = Field(min_length=1)
    body_template: str = Field(min_length=1)


class TemplateUpdate(BaseModel):
    name: str | None = None
    subject_template: str | None = None
    body_template: str | None = None


class TemplateOut(BaseModel):
    id: int
    name: str
    subject_template: str
    body_template: str
    created_at: str
    updated_at: str


class TemplateRuleCreate(BaseModel):
    email_destination: str = "any"
    job_role: str = "any"
    job_source: str = "any"
    template_id: int
    priority: int = 10


class TemplateRuleOut(BaseModel):
    id: int
    email_destination: str
    job_role: str
    job_source: str
    template_id: int
    template_name: str | None = None
    priority: int
    created_at: str


class RuleMatchPreviewRequest(BaseModel):
    email_destination: str
    job_role: str
    job_source: str
    company_name: str = "Acme Corp"
    template_id: int | None = None
    job_id: str = "REQ-1042"
    job_title: str = "Software Engineer"
    sender_name: str | None = None


class JobRoleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class JobRoleOut(BaseModel):
    id: int
    name: str
    is_active: bool


class OptionCreate(BaseModel):
    label: str = Field(min_length=1, max_length=80)


class OptionOut(BaseModel):
    id: int
    key: str
    label: str
    is_active: bool


class SettingsOut(BaseModel):
    smtp_email: str
    smtp_host: str
    smtp_port: int
    has_smtp_app_password: bool
    sender_name: str
    has_gemini_api_key: bool
    gemini_model: str
    dry_run: bool
    send_delay_seconds: float
    resume_url: str
    gmail_client_id: str = ""
    has_gmail_client_secret: bool = False
    has_gmail_refresh_token: bool = False


class SettingsUpdate(BaseModel):
    smtp_email: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_app_password: str | None = None
    sender_name: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    dry_run: bool | None = None
    send_delay_seconds: float | None = None
    resume_url: str | None = None
    gmail_client_id: str | None = None
    gmail_client_secret: str | None = None
    gmail_refresh_token: str | None = None
