"""Sign-in, user administration, project membership, and per-request authorization.

Active only with AUTH_MODE=users. ``authorize`` runs before every route of the
main API router: it identifies the user from the session cookie or a Bearer
token and, for project routes, checks the user's role. Non-members get 404 so
the existence of a project is not revealed.
"""

from __future__ import annotations

import os
import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.auth import auth_mode
from app.models.entities import ProjectMember, User
from app.services import accounts

USER_COOKIE = "radar_user"
_PROJECT_ROOT = re.compile(r"^/api/projects/[^/]+$")


def _sessions():
    from app.api.routes import ingestion_service

    return ingestion_service.sessions()


def _token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(USER_COOKIE)


def required_role(method: str, path: str) -> str:
    if method in {"GET", "HEAD", "OPTIONS"}:
        return "viewer"
    if (_PROJECT_ROOT.match(path) and method in {"DELETE", "PATCH"}) or "/members" in path:
        return "owner"
    return "editor"


def current_user(request: Request) -> User:
    with _sessions() as session:
        user = accounts.user_for_token(session, _token(request))
        session.commit()
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"message": "Sign in required.", "auth": "users"},
            )
        session.expunge(user)
        return user


def authorize(request: Request) -> None:
    """Dependency of the main API router: authentication and project roles."""
    if auth_mode() != "users":
        return
    user = current_user(request)
    request.state.user = user
    project_id = request.path_params.get("project_id")
    if project_id:
        with _sessions() as session:
            role = accounts.role_in(session, user, project_id)
        if role is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Project '{project_id}' was not found.")
        needed = required_role(request.method, request.url.path)
        if not accounts.has_role(role, needed):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This needs the {needed} role in the project; you are {role}.",
            )
    elif request.url.path == "/api/quality" and not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrators only.")


def signed_in_user(request: Request) -> User | None:
    """The user set by ``authorize`` (None when accounts are not enabled)."""
    return getattr(request.state, "user", None)


# ------------------------------------------------------------------ endpoints

router = APIRouter(prefix="/api", tags=["accounts"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class UserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=10, max_length=256)
    is_admin: bool = False


class MemberUpdate(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    role: str = Field(pattern="^(viewer|editor|owner)$")


def _user_view(user: User) -> dict:
    return {"id": user.id, "username": user.username, "is_admin": user.is_admin}


def _require_users_mode() -> None:
    if auth_mode() != "users":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User accounts are not enabled (AUTH_MODE).")


@router.post("/auth/login")
def login(payload: LoginRequest, response: Response) -> dict:
    """Sign in; sets an HttpOnly session cookie and returns the token for API clients."""
    _require_users_mode()
    with _sessions() as session:
        user = accounts.authenticate(session, payload.username, payload.password)
        if user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Wrong username or password.")
        token = accounts.start_session(session, user)
        view = _user_view(user)
        session.commit()
    response.set_cookie(
        USER_COOKIE, token, httponly=True, samesite="strict", max_age=accounts.SESSION_HOURS * 3600,
        secure=os.getenv("SESSION_COOKIE_SECURE", "").lower() in {"1", "true", "yes"},
    )
    return {"user": view, "token": token, "expires_in": accounts.SESSION_HOURS * 3600}


@router.post("/auth/logout")
def logout(request: Request, response: Response) -> dict:
    with _sessions() as session:
        accounts.end_session(session, _token(request))
        session.commit()
    response.delete_cookie(USER_COOKIE)
    return {"signed_out": True}


@router.get("/auth/me")
def me(request: Request) -> dict:
    """The signed-in user, or the active authentication mode when accounts are off."""
    if auth_mode() != "users":
        return {"auth_mode": auth_mode(), "user": None}
    return {"auth_mode": "users", "user": _user_view(current_user(request))}


@router.get("/users")
def list_users(user: User = Depends(current_user)) -> list[dict]:
    _require_users_mode()
    if not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrators only.")
    with _sessions() as session:
        return [_user_view(u) for u in session.scalars(select(User).order_by(User.username))]


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(payload: UserCreate, user: User = Depends(current_user)) -> dict:
    _require_users_mode()
    if not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrators only.")
    with _sessions() as session:
        try:
            created = accounts.create_user(session, payload.username, payload.password, payload.is_admin)
        except accounts.AccountError as error:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
        view = _user_view(created)
        session.commit()
        return view


def _project_role(request: Request, project_id: str, needed: str) -> User:
    user = current_user(request)
    with _sessions() as session:
        role = accounts.role_in(session, user, project_id)
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Project '{project_id}' was not found.")
    if not accounts.has_role(role, needed):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"This needs the {needed} role.")
    return user


@router.get("/projects/{project_id}/members")
def list_members(project_id: str, request: Request) -> list[dict]:
    _require_users_mode()
    _project_role(request, project_id, "viewer")
    with _sessions() as session:
        members = session.scalars(
            select(ProjectMember).where(ProjectMember.project_id == project_id)
        ).all()
        return [{**_user_view(m.user), "role": m.role} for m in members]


@router.put("/projects/{project_id}/members")
def set_member(project_id: str, payload: MemberUpdate, request: Request) -> dict:
    """Add a user to the project or change their role (owners only)."""
    _require_users_mode()
    _project_role(request, project_id, "owner")
    with _sessions() as session:
        try:
            member = accounts.set_member(session, project_id, payload.username, payload.role)
        except accounts.AccountError as error:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
        view = {**_user_view(member.user), "role": member.role}
        session.commit()
        return view


@router.delete("/projects/{project_id}/members/{user_id}")
def remove_member(project_id: str, user_id: str, request: Request) -> dict:
    _require_users_mode()
    _project_role(request, project_id, "owner")
    with _sessions() as session:
        try:
            accounts.remove_member(session, project_id, user_id)
        except KeyError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not a member.")
        except accounts.AccountError as error:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
        session.commit()
        return {"removed": user_id}
