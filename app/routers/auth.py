from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import (
    create_admin_token,
    hash_password,
    require_admin,
    verify_admin_credentials,
)
from app.database import get_db, utc_now_iso
from app.schemas import ChangePasswordRequest, LoginRequest, LoginResponse

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest) -> LoginResponse:
    db = get_db()
    if not verify_admin_credentials(db, payload.username, payload.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin username or password",
        )
    token = create_admin_token(payload.username.strip())
    return LoginResponse(access_token=token, username=payload.username.strip())


@router.get("/me")
def get_current_admin(username: str = Depends(require_admin)) -> dict:
    return {"username": username, "role": "admin"}


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    username: str = Depends(require_admin),
) -> dict:
    db = get_db()
    if not verify_admin_credentials(db, username, payload.current_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    db.admins.update_one(
        {"username": username},
        {
            "$set": {
                "password_hash": hash_password(payload.new_password),
                "updated_at": utc_now_iso(),
            }
        },
    )
    return {"ok": True, "message": "Admin password updated"}
