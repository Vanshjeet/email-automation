from collections import defaultdict
from datetime import datetime, timezone
from fastapi import APIRouter

from app.database import get_db

router = APIRouter(prefix="/api/stats", tags=["stats"])


@router.get("")
def get_dashboard_stats() -> dict:
    db = get_db()
    today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    all_apps = list(db.applications.find({}))

    total_sent = 0
    sent_today = 0
    queued_count = 0
    flagged_count = 0
    failed_count = 0
    unique_companies: set[str] = set()

    company_buckets: dict[str, dict] = {}
    role_counts: dict[str, int] = defaultdict(int)
    dest_counts: dict[str, int] = defaultdict(int)
    source_counts: dict[str, int] = defaultdict(int)

    for doc in all_apps:
        st = doc.get("status")
        if st == "queued":
            queued_count += 1
        elif st == "flagged":
            flagged_count += 1
        elif st == "failed":
            failed_count += 1
        elif st == "sent":
            total_sent += 1
            sent_at = str(doc.get("sent_at") or "")
            if sent_at.startswith(today_prefix):
                sent_today += 1

            raw_company = str(doc.get("company_name") or "").strip()
            if raw_company:
                unique_companies.add(raw_company.lower())
            display_company = raw_company or "(Unknown Company)"
            bucket_key = raw_company.lower()

            if bucket_key not in company_buckets:
                company_buckets[bucket_key] = {
                    "company_name": display_company,
                    "count": 0,
                    "last_applied_at": None,
                    "roles": set(),
                }
            bucket = company_buckets[bucket_key]
            bucket["count"] += 1
            if sent_at and (
                bucket["last_applied_at"] is None or sent_at > bucket["last_applied_at"]
            ):
                bucket["last_applied_at"] = sent_at
            if doc.get("job_role"):
                bucket["roles"].add(doc["job_role"])

            if doc.get("job_role"):
                role_counts[doc["job_role"]] += 1
            if doc.get("email_destination"):
                dest_counts[doc["email_destination"]] += 1
            if doc.get("job_source"):
                source_counts[doc["job_source"]] += 1

    by_company = sorted(
        [
            {
                "company_name": b["company_name"],
                "count": b["count"],
                "last_applied_at": b["last_applied_at"],
                "roles": sorted(b["roles"]),
            }
            for b in company_buckets.values()
        ],
        key=lambda x: (-x["count"], -(0 if not x["last_applied_at"] else 1), x["company_name"]),
    )

    return {
        "total_sent": total_sent,
        "sent_today": sent_today,
        "queued_count": queued_count,
        "flagged_count": flagged_count,
        "failed_count": failed_count,
        "unique_companies_applied": len(unique_companies),
        "by_company": by_company,
        "by_role": [
            {"job_role": k, "count": v}
            for k, v in sorted(role_counts.items(), key=lambda kv: -kv[1])
        ],
        "by_destination": [
            {"email_destination": k, "count": v}
            for k, v in sorted(dest_counts.items(), key=lambda kv: -kv[1])
        ],
        "by_source": [
            {"job_source": k, "count": v}
            for k, v in sorted(source_counts.items(), key=lambda kv: -kv[1])
        ],
    }
