"""User accounts, sessions, and project membership (AUTH_MODE=users).

Passwords are hashed with scrypt and a random salt. Session tokens are random
and only their SHA-256 digest is stored, so a copy of the database cannot be
used to sign in. Project roles:

* ``viewer``: read findings, reports, and documents;
* ``editor``: also upload, analyse, manage rules, and review findings;
* ``owner``: also change settings, delete, and manage members.

Administrators can access every project and manage users.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
import re
import secrets
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.entities import Project, ProjectMember, User, UserSession

ROLES = ("viewer", "editor", "owner")
SESSION_HOURS = 12
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}
_USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")


class AccountError(ValueError):
    pass


def hash_password(password: str) -> str:
    if len(password) < 10:
        raise AccountError("Passwords must be at least 10 characters.")
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _scheme, n, r, p, salt, digest = stored.split("$")
        candidate = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), dklen=32, n=int(n), r=int(r), p=int(p)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate.hex(), digest)


def create_user(session: Session, username: str, password: str, is_admin: bool = False) -> User:
    username = username.strip().lower()
    if not _USERNAME.match(username):
        raise AccountError("Usernames use 2-64 lower-case letters, digits, dots, dashes, or underscores.")
    if session.scalar(select(User).where(User.username == username)):
        raise AccountError(f"User '{username}' already exists.")
    user = User(
        id=str(uuid4()), username=username, password_hash=hash_password(password),
        is_admin=is_admin, created_at=datetime.now(timezone.utc),
    )
    session.add(user)
    session.flush()
    return user


def authenticate(session: Session, username: str, password: str) -> User | None:
    user = session.scalar(select(User).where(User.username == username.strip().lower()))
    if user is None:
        # Spend the same time as a real check so usernames cannot be probed by timing.
        verify_password(password, "scrypt$16384$8$00$00")
        return None
    return user if verify_password(password, user.password_hash) else None


def start_session(session: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    session.add(UserSession(
        id=_digest(token), user_id=user.id, created_at=now, expires_at=now + timedelta(hours=SESSION_HOURS),
    ))
    session.execute(delete(UserSession).where(UserSession.expires_at < now.replace(tzinfo=None)))
    return token


def user_for_token(session: Session, token: str | None) -> User | None:
    if not token:
        return None
    record = session.get(UserSession, _digest(token))
    if record is None:
        return None
    expires = record.expires_at if record.expires_at.tzinfo else record.expires_at.replace(tzinfo=timezone.utc)
    if expires < datetime.now(timezone.utc):
        session.delete(record)
        return None
    return session.get(User, record.user_id)


def end_session(session: Session, token: str | None) -> None:
    if token:
        session.execute(delete(UserSession).where(UserSession.id == _digest(token)))


def role_in(session: Session, user: User, project_id: str) -> str | None:
    """The user's role in a project: owner for administrators, None for non-members."""
    if user.is_admin:
        return "owner" if session.get(Project, project_id) else None
    member = session.get(ProjectMember, (project_id, user.id))
    return member.role if member else None


def has_role(role: str | None, required: str) -> bool:
    return role is not None and ROLES.index(role) >= ROLES.index(required)


def set_member(session: Session, project_id: str, username: str, role: str) -> ProjectMember:
    if role not in ROLES:
        raise AccountError(f"Role must be one of {', '.join(ROLES)}.")
    user = session.scalar(select(User).where(User.username == username.strip().lower()))
    if user is None:
        raise AccountError(f"No user named '{username}'.")
    member = session.get(ProjectMember, (project_id, user.id))
    if member is None:
        member = ProjectMember(project_id=project_id, user_id=user.id, role=role,
                               created_at=datetime.now(timezone.utc))
        session.add(member)
    else:
        if member.role == "owner" and role != "owner":
            _keep_an_owner(session, project_id, user.id)
        member.role = role
    session.flush()
    return member


def remove_member(session: Session, project_id: str, user_id: str) -> None:
    member = session.get(ProjectMember, (project_id, user_id))
    if member is None:
        raise KeyError(user_id)
    if member.role == "owner":
        _keep_an_owner(session, project_id, user_id)
    session.delete(member)


def _keep_an_owner(session: Session, project_id: str, leaving_user_id: str) -> None:
    owners = session.scalars(
        select(ProjectMember.user_id).where(ProjectMember.project_id == project_id, ProjectMember.role == "owner")
    ).all()
    if set(owners) == {leaving_user_id}:
        raise AccountError("A project must keep at least one owner.")


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
