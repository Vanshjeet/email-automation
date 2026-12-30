from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import create_admin_token, require_admin, verify_admin_credentials
from app.schemas import LoginRequest, LoginResponse

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest) -> LoginResponse:
    if not verify_admin_credentials(payload.username, payload.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin username or password",
        )
    token = create_admin_token(payload.username.strip())
    return LoginResponse(access_token=token, username=payload.username.strip())


@router.get("/me")
def get_current_admin(username: str = Depends(require_admin)) -> dict:
    return {"username": username, "role": "admin"}
