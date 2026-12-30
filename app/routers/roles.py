import re
from fastapi import APIRouter, Depends, HTTPException, status
from pymongo import ASCENDING

from app.auth import require_admin
from app.database import get_db, next_sequence, utc_now_iso
from app.schemas import JobRoleCreate, JobRoleOut, OptionCreate, OptionOut

router = APIRouter(tags=["roles"])


def _slugify(label: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_")
    return slug or "option"


@router.get("/api/roles", response_model=list[JobRoleOut])
def list_active_roles() -> list[JobRoleOut]:
    db = get_db()
    docs = db.job_roles.find({"is_active": True}).sort("id", ASCENDING)
    return [
        JobRoleOut(id=int(d["id"]), name=d["name"], is_active=bool(d["is_active"]))
        for d in docs
    ]


@router.get("/api/options")
def list_all_options() -> dict:
    db = get_db()
    roles = [
        {"id": int(d["id"]), "name": d["name"], "is_active": bool(d["is_active"])}
        for d in db.job_roles.find({"is_active": True}).sort("id", ASCENDING)
    ]
    destinations = [
        {
            "id": int(d["id"]),
            "key": d["key"],
            "label": d["label"],
            "is_active": bool(d["is_active"]),
        }
        for d in db.email_destinations.find({"is_active": True}).sort("id", ASCENDING)
    ]
    sources = [
        {
            "id": int(d["id"]),
            "key": d["key"],
            "label": d["label"],
            "is_active": bool(d["is_active"]),
        }
        for d in db.job_sources.find({"is_active": True}).sort("id", ASCENDING)
    ]
    return {
        "roles": roles,
        "destinations": destinations,
        "sources": sources,
    }


@router.post(
    "/api/admin/roles",
    response_model=JobRoleOut,
    status_code=status.HTTP_201_CREATED,
)
def create_role(
    payload: JobRoleCreate,
    _: str = Depends(require_admin),
) -> JobRoleOut:
    db = get_db()
    name = payload.name.strip()
    existing = db.job_roles.find_one(
        {"name": {"$regex": f"^{re.escape(name)}$", "$options": "i"}}
    )
    if existing:
        raise HTTPException(status_code=409, detail="Role already exists")

    doc = {
        "id": next_sequence(db, "job_roles"),
        "name": name,
        "is_active": True,
        "created_at": utc_now_iso(),
    }
    db.job_roles.insert_one(doc)
    return JobRoleOut(id=int(doc["id"]), name=name, is_active=True)


@router.delete("/api/admin/roles/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_role(role_id: int, _: str = Depends(require_admin)) -> None:
    db = get_db()
    res = db.job_roles.delete_one({"id": role_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Role not found")


@router.post(
    "/api/admin/destinations",
    response_model=OptionOut,
    status_code=status.HTTP_201_CREATED,
)
def create_destination(
    payload: OptionCreate,
    _: str = Depends(require_admin),
) -> OptionOut:
    db = get_db()
    label = payload.label.strip()
    key = _slugify(label)
    if db.email_destinations.find_one({"key": key}):
        raise HTTPException(status_code=409, detail="Destination option already exists")

    doc = {
        "id": next_sequence(db, "email_destinations"),
        "key": key,
        "label": label,
        "is_active": True,
        "created_at": utc_now_iso(),
    }
    db.email_destinations.insert_one(doc)
    return OptionOut(id=int(doc["id"]), key=key, label=label, is_active=True)


@router.delete("/api/admin/destinations/{opt_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_destination(opt_id: int, _: str = Depends(require_admin)) -> None:
    db = get_db()
    if db.email_destinations.count_documents({}) <= 1:
        raise HTTPException(status_code=400, detail="Cannot delete the last destination option")
    res = db.email_destinations.delete_one({"id": opt_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Destination option not found")


@router.post(
    "/api/admin/sources",
    response_model=OptionOut,
    status_code=status.HTTP_201_CREATED,
)
def create_source(
    payload: OptionCreate,
    _: str = Depends(require_admin),
) -> OptionOut:
    db = get_db()
    label = payload.label.strip()
    key = _slugify(label)
    if db.job_sources.find_one({"key": key}):
        raise HTTPException(status_code=409, detail="Job source option already exists")

    doc = {
        "id": next_sequence(db, "job_sources"),
        "key": key,
        "label": label,
        "is_active": True,
        "created_at": utc_now_iso(),
    }
    db.job_sources.insert_one(doc)
    return OptionOut(id=int(doc["id"]), key=key, label=label, is_active=True)


@router.delete("/api/admin/sources/{opt_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_source(opt_id: int, _: str = Depends(require_admin)) -> None:
    db = get_db()
    if db.job_sources.count_documents({}) <= 1:
        raise HTTPException(status_code=400, detail="Cannot delete the last job source option")
    res = db.job_sources.delete_one({"id": opt_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Job source option not found")
