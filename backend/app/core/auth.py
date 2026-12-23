"""Sign-in, sessions and per-page permissions.

Passwords are stored as PBKDF2-SHA256 hashes. A login creates a random session
token sent as an HttpOnly cookie; only its SHA-256 is stored.

An admin can do everything, including managing users. Every other user has, for
each department, 'none', 'view' or 'edit'. The API checks this on every call.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
from html import escape
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core import audit
from app.core.config import settings
from app.core.database import engine

log = logging.getLogger(__name__)

COOKIE = "mtms_session"
SESSION_DAYS = 14
ITERATIONS = 600_000
MAX_FAILED, LOCK_MINUTES = 8, 15
LEVELS = ("none", "view", "edit")

# The tables below are filled by the modules at start-up with register_pages(), register_paths() and
# register_file_rule(). The core itself knows no page: a path that no module registered is admin only.

# one access setting per menu page, grouped and named like the menu: [(group, [(key, label), ...]), ...]
SECTIONS: list[tuple[str, list[tuple[str, str]]]] = []
DEPARTMENTS: dict[str, str] = {}
# a page that has no setting yet for a user takes the setting of its parent page
PARENT: dict[str, str] = {}
# which pages each API path belongs to (first match wins; access to any one of them is enough)
PATH_DEPARTMENT: list[tuple[str, tuple[str, ...]]] = []
# who may open a file under /files/: (text found in the real folder path, pages that may open it)
FILE_RULES: list[tuple[str, tuple[str, ...]]] = []
FILE_DEFAULT: tuple[str, ...] = ()
# open to every signed-in user
ANY_USER: tuple[str, ...] = ("/api/auth/me", "/api/auth/password")
ADMIN_ONLY: tuple[str, ...] = ("/api/auth/users", "/api/auth/invite", "/api/auth/mail-status", "/api/admin/")


def register_pages(group: str, pages: list[tuple[str, str]], parents: dict[str, str] | None = None) -> None:
    """A module adds its menu pages, so an admin can give each user none / view / edit on them."""
    for existing_group, existing in SECTIONS:
        if existing_group == group:
            existing.extend(p for p in pages if p not in existing)
            break
    else:
        SECTIONS.append((group, list(pages)))
    DEPARTMENTS.update(dict(pages))
    PARENT.update(parents or {})


def register_paths(paths: list[tuple[str, tuple[str, ...]]], any_user: tuple[str, ...] = (), admin_only: tuple[str, ...] = ()) -> None:
    """A module says which page each of its API paths belongs to. Longer paths are checked first."""
    global ANY_USER, ADMIN_ONLY
    PATH_DEPARTMENT.extend(paths)
    PATH_DEPARTMENT.sort(key=lambda item: -len(item[0]))
    ANY_USER = tuple(dict.fromkeys(ANY_USER + tuple(any_user)))
    ADMIN_ONLY = tuple(dict.fromkeys(ADMIN_ONLY + tuple(admin_only)))


def register_file_rule(folder_text: str, pages: tuple[str, ...]) -> None:
    FILE_RULES.append((folder_text.lower(), tuple(pages)))


router = APIRouter(prefix="/api/auth", tags=["auth"])


# ------------------------------------------------------------------ helpers
def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS).hex()
    return f"pbkdf2-sha256${ITERATIONS}${salt}${digest}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt, digest = stored.split("$")
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations)).hex()
        return hmac.compare_digest(candidate, digest)
    except (ValueError, TypeError):
        return False


def needs_rehash(stored: str) -> bool:
    try:
        return int(stored.split("$")[1]) < ITERATIONS
    except (IndexError, ValueError):
        return True


# checked when the username does not exist, so a wrong username takes as long as a wrong password
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _check_strength(password: str) -> None:
    if len(password) < 8 or password.isdigit() or password.isalpha():
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters and mix letters with numbers or symbols")


def _clean_permissions(raw: dict[str, Any] | None) -> dict[str, str]:
    raw = raw or {}
    out = {}
    for dept in DEPARTMENTS:
        value = raw.get(dept)
        if value not in LEVELS:  # not set yet for this page: keep what the person had for its old department
            value = raw.get(PARENT.get(dept, ""))
        out[dept] = value if value in LEVELS else "none"
    return out


def level(user: dict[str, Any], department: str) -> str:
    if user.get("is_admin"):
        return "edit"
    return (user.get("permissions") or {}).get(department, "none")


def can(user: dict[str, Any], department: str, write: bool = False) -> bool:
    return level(user, department) == "edit" if write else level(user, department) in ("view", "edit")


def department_for_path(path: str) -> tuple[str, ...] | None:
    return next((depts for prefix, depts in PATH_DEPARTMENT if path.startswith(prefix)), None)


def department_for_file(real_path: str) -> tuple[str, ...]:
    """Who may open a file under /files/. Give the RESOLVED path on disk, not the address typed in the browser:
    an address can name the same folder in several ways (encoding, short names), the resolved path cannot."""
    lowered = str(real_path).replace("\\", "/").lower()
    return next((pages for folder_text, pages in FILE_RULES if folder_text in lowered), FILE_DEFAULT)


def user_for_request(request: Request) -> dict[str, Any] | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT u.user_id, u.username, u.full_name, u.is_admin, u.permissions FROM app_sessions s "
            "JOIN app_users u USING (user_id) "
            "WHERE s.token_hash = :t AND s.expires_at > CURRENT_TIMESTAMP AND u.active"), {"t": _token_hash(token)}).first()
    if not row:
        return None
    user = dict(row._mapping)
    user["permissions"] = _clean_permissions(user["permissions"] if isinstance(user["permissions"], dict)
                                             else json.loads(user["permissions"] or "{}"))
    return user


def _start_session(response: Response, request: Request, user_id: int) -> None:
    token = secrets.token_urlsafe(32)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM app_sessions WHERE expires_at < CURRENT_TIMESTAMP"))
        conn.execute(text(
            "INSERT INTO app_sessions (token_hash, user_id, expires_at) "
            f"VALUES (:t, :u, CURRENT_TIMESTAMP + INTERVAL '{SESSION_DAYS} days')"), {"t": _token_hash(token), "u": user_id})
        conn.execute(text("UPDATE app_users SET last_login = CURRENT_TIMESTAMP, failed_logins = 0, locked_until = NULL "
                          "WHERE user_id = :u"), {"u": user_id})
    # secure=True when reached over https (e.g. from outside through a tunnel)
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=secure, path="/")


def _admin(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None)
    if not user or not user["is_admin"]:
        raise HTTPException(status_code=403, detail="Only an admin can do this")
    return user


# --------------------------------------------------------------- endpoints
class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class Setup(Credentials):
    full_name: str | None = Field(default=None, max_length=200)


@router.get("/status")
def status(request: Request):
    """Whether the first admin still has to be created, and who is signed in."""
    try:
        with engine.connect() as conn:
            needs_setup = not conn.execute(text("SELECT EXISTS (SELECT 1 FROM app_users)")).scalar()
        user = user_for_request(request)
        if user is None:  # an anonymous caller learns nothing about the pages of this installation
            return {"needs_setup": needs_setup, "user": None}
        return {"needs_setup": needs_setup, "user": user, "departments": DEPARTMENTS, "sections": SECTIONS}
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database not available") from exc


@router.get("/me")
def me(request: Request):
    return {"user": request.state.user, "departments": DEPARTMENTS, "sections": SECTIONS}


@router.post("/setup")
def setup(body: Setup, request: Request, response: Response):
    """Create the first admin. Works only while there are no users at all."""
    _check_strength(body.password)
    with engine.begin() as conn:
        conn.execute(text("LOCK TABLE app_users IN EXCLUSIVE MODE"))
        if conn.execute(text("SELECT EXISTS (SELECT 1 FROM app_users)")).scalar():
            raise HTTPException(status_code=409, detail="An admin already exists: sign in instead")
        user_id = conn.execute(text(
            "INSERT INTO app_users (username, full_name, is_admin, password_hash) VALUES (:u, :n, TRUE, :p) RETURNING user_id"),
            {"u": body.username.strip().lower(), "n": body.full_name, "p": hash_password(body.password)}).scalar_one()
        audit.log(conn, request, "user added", "app_users", user_id, f"first admin {body.username.strip().lower()}")
    _start_session(response, request, user_id)
    return {"created": body.username.strip().lower(), "admin": True}


@router.post("/login")
def login(body: Credentials, request: Request, response: Response):
    username = body.username.strip().lower()
    failed = False
    with engine.begin() as conn:
        user = conn.execute(text(  # sign in with the username or, for invited users, the email
            "SELECT user_id, password_hash, active, COALESCE(locked_until > CURRENT_TIMESTAMP, FALSE) AS locked "
            "FROM app_users WHERE username = :u OR lower(email) = :u ORDER BY username = :u DESC LIMIT 1 FOR UPDATE"), {"u": username}).first()
        password_ok = check_password(body.password, user.password_hash if user else _DUMMY_HASH)
        if not user or user.locked or not user.active or not password_ok:
            failed = True
            if user and not user.locked:
                # counted inside this transaction, which is committed before the error is answered;
                # a lock that has run out starts the count again, so one typo does not lock the account anew
                conn.execute(text(
                    "UPDATE app_users SET "
                    "failed_logins = CASE WHEN locked_until IS NOT NULL THEN 1 ELSE failed_logins + 1 END, "
                    "locked_until = CASE WHEN locked_until IS NULL AND failed_logins + 1 >= :max "
                    f"THEN CURRENT_TIMESTAMP + INTERVAL '{LOCK_MINUTES} minutes' ELSE NULL END WHERE user_id = :id"),
                    {"max": MAX_FAILED, "id": user.user_id})
        elif needs_rehash(user.password_hash):  # stored with fewer rounds than today's setting: upgrade quietly
            conn.execute(text("UPDATE app_users SET password_hash = :p WHERE user_id = :id"),
                         {"p": hash_password(body.password), "id": user.user_id})
    if failed:  # one answer for a wrong name, a wrong password and a locked account: it does not say which names exist
        raise HTTPException(status_code=401, detail="Wrong username or password. After several wrong passwords an account "
                                                    f"is locked for {LOCK_MINUTES} minutes.")
    _start_session(response, request, user.user_id)
    return {"signed_in": username}


@router.post("/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM app_sessions WHERE token_hash = :t"), {"t": _token_hash(token)})
    response.delete_cookie(COOKIE, path="/")
    return {"signed_out": True}


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(max_length=200)


@router.post("/password")
def change_own_password(body: PasswordChange, request: Request):
    user = request.state.user
    _check_strength(body.new_password)
    with engine.begin() as conn:
        stored = conn.execute(text("SELECT password_hash FROM app_users WHERE user_id = :u"), {"u": user["user_id"]}).scalar()
        if not check_password(body.current_password, stored):
            raise HTTPException(status_code=400, detail="The current password is wrong")
        conn.execute(text("UPDATE app_users SET password_hash = :p WHERE user_id = :u"),
                     {"p": hash_password(body.new_password), "u": user["user_id"]})
        conn.execute(text("DELETE FROM app_sessions WHERE user_id = :u AND token_hash <> :t"),  # sign out other devices
                     {"u": user["user_id"], "t": _token_hash(request.cookies.get(COOKIE, ""))})
        audit.log(conn, request, "password", "app_users", user["user_id"], "changed own password")
    return {"changed": True}


# ------------------------------------------------------------- user admin
class NewUser(BaseModel):
    username: str = Field(min_length=2, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    full_name: str | None = Field(default=None, max_length=200)
    is_admin: bool = False
    permissions: dict[str, str] = {}
    password: str = Field(max_length=200)


class UserUpdate(BaseModel):
    full_name: str | None = None
    is_admin: bool | None = None
    permissions: dict[str, str] | None = None
    active: bool | None = None
    password: str | None = Field(default=None, max_length=200)


@router.get("/users")
def list_users(request: Request):
    _admin(request)
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT user_id, username, email, full_name, is_admin, permissions, active, last_login, created_at, "
            "COALESCE(locked_until > CURRENT_TIMESTAMP, FALSE) AS locked FROM app_users ORDER BY is_admin DESC, username")).all()
    items = []
    for row in rows:
        item = dict(row._mapping)
        item["permissions"] = _clean_permissions(item["permissions"])
        items.append(item)
    return {"items": items, "departments": DEPARTMENTS, "sections": SECTIONS, "levels": list(LEVELS)}


@router.post("/users")
def create_user(body: NewUser, request: Request):
    _admin(request)
    _check_strength(body.password)
    try:
        with engine.begin() as conn:
            user_id = conn.execute(text(
                "INSERT INTO app_users (username, full_name, is_admin, permissions, password_hash) "
                "VALUES (:u, :n, :a, CAST(:perm AS jsonb), :p) RETURNING user_id"),
                {"u": body.username.strip().lower(), "n": body.full_name, "a": body.is_admin,
                 "perm": json.dumps(_clean_permissions(body.permissions)), "p": hash_password(body.password)}).scalar_one()
            audit.log(conn, request, "user added", "app_users", user_id,
                      f"{body.username.strip().lower()}{' (admin)' if body.is_admin else ''}")
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="That username is already taken") from exc
    return {"created": user_id}


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserUpdate, request: Request):
    admin = _admin(request)
    values = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None or k == "full_name"}
    changed = sorted(values)   # field names only: a password or its hash is never written to the audit trail
    if user_id == admin["user_id"] and (values.get("is_admin") is False or values.get("active") is False):
        raise HTTPException(status_code=400, detail="You cannot remove your own admin rights or disable yourself")
    if values.get("password"):
        _check_strength(values["password"])
        values["password_hash"] = hash_password(values.pop("password"))
    else:
        values.pop("password", None)
    if "permissions" in values:
        values["permissions"] = json.dumps(_clean_permissions(values["permissions"]))
    if not values:
        raise HTTPException(status_code=400, detail="Nothing to update")
    assignments = ", ".join(f"{k} = CAST(:{k} AS jsonb)" if k == "permissions" else f"{k} = :{k}" for k in values)
    with engine.begin() as conn:
        done = conn.execute(text(f"UPDATE app_users SET {assignments}, failed_logins = 0, locked_until = NULL "
                                 "WHERE user_id = :id"), {**values, "id": user_id}).rowcount
        if "password_hash" in values or values.get("active") is False:
            conn.execute(text("DELETE FROM app_sessions WHERE user_id = :id"), {"id": user_id})  # sign them out everywhere
        if done:
            detail = {k: [None, values[k]] for k in ("is_admin", "active", "permissions") if k in values}
            audit.log(conn, request, "user changed", "app_users", user_id, "changed: " + ", ".join(changed), detail)
    if not done:
        raise HTTPException(status_code=404, detail="User not found")
    return {"updated": user_id}


# ------------------------------------------------- invitations and resets
INVITE_HOURS, RESET_HOURS = 48, 2


def _public_base(request: Request, trusted: bool) -> str | None:
    """Address used in emailed links: MTMS_PUBLIC_URL. Without it, the address the page was opened on is used only
    for a signed-in admin (an invitation). A forgotten-password request is anonymous, so its Host header could be
    forged to send the victim a link to another site: there the configured address is required."""
    if settings.public_url:
        return settings.public_url
    if not trusted:
        return None
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
    return f"{scheme}://{request.headers.get('host', request.url.netloc)}"


def _new_token(conn, kind: str, hours: int, **values: Any) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute(text(
        "INSERT INTO app_tokens (token_hash, kind, email, full_name, is_admin, permissions, user_id, created_by, expires_at) "
        "VALUES (:t, :kind, :email, :name, :admin, CAST(:perm AS jsonb), :uid, :by, "
        f"CURRENT_TIMESTAMP + INTERVAL '{hours} hours')"),
        {"t": _token_hash(token), "kind": kind, "email": values["email"], "name": values.get("full_name"),
         "admin": values.get("is_admin", False), "perm": json.dumps(values.get("permissions") or {}),
         "uid": values.get("user_id"), "by": values.get("created_by")})
    return token


def _mail_link(to: str, subject: str, intro: str, link: str, button: str, hours: int) -> str | None:
    """Send the link; returns None when sent, or the reason it was not."""
    from app.core.mailer import send_mail

    name, safe_intro, safe_link = escape(settings.app_name), escape(intro), escape(link, quote=True)
    text_body = f"{intro}\n\n{link}\n\nThe link works once and expires in {hours} hours.\n{settings.app_name}"
    html_body = (f"<div style='font-family:Arial,sans-serif;font-size:15px;color:#17243a'><p>{safe_intro}</p>"
                 f"<p><a href='{safe_link}' style='display:inline-block;background:#4361ee;color:#fff;padding:12px 20px;"
                 f"border-radius:8px;text-decoration:none;font-weight:bold'>{escape(button)}</a></p>"
                 f"<p style='color:#71809a;font-size:12px'>The link works once and expires in {hours} hours. "
                 f"If the button does not work, copy this address into your browser:<br>{safe_link}</p>"
                 f"<p style='color:#71809a;font-size:12px'>{name}</p></div>")
    try:
        send_mail(to, subject, text_body, html_body)
        return None
    except RuntimeError as exc:
        return str(exc)


class Invite(BaseModel):
    email: str = Field(min_length=5, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    full_name: str | None = Field(default=None, max_length=200)
    is_admin: bool = False
    permissions: dict[str, str] = {}


@router.post("/invite")
def invite(body: Invite, request: Request):
    """Invite someone by email: they get a link to choose their own password."""
    admin = _admin(request)
    email = body.email.strip().lower()
    with engine.begin() as conn:
        if conn.execute(text("SELECT EXISTS (SELECT 1 FROM app_users WHERE lower(email) = :e OR username = :e)"), {"e": email}).scalar():
            raise HTTPException(status_code=409, detail="This email already has an account")
        conn.execute(text("UPDATE app_tokens SET used_at = CURRENT_TIMESTAMP WHERE kind = 'invite' AND email = :e AND used_at IS NULL"),
                     {"e": email})  # an older, unused invitation stops working
        token = _new_token(conn, "invite", INVITE_HOURS, email=email, full_name=body.full_name, is_admin=body.is_admin,
                           permissions=_clean_permissions(body.permissions), created_by=admin["username"])
        audit.log(conn, request, "user invited", "app_users", None, f"{email}{' (admin)' if body.is_admin else ''}")
    link = f"{_public_base(request, trusted=True)}/login.html?invite={token}"
    who = admin["full_name"] or admin["username"]
    problem = _mail_link(email, f"Your access to {settings.app_name}",
                         f"Hello{(' ' + body.full_name) if body.full_name else ''}, {who} has given you access to "
                         f"{settings.app_name}. Open the link below and choose your password.",
                         link, "Set my password", INVITE_HOURS)
    return {"email": email, "emailed": problem is None, "problem": problem, "link": link, "expires_hours": INVITE_HOURS}


class Token(BaseModel):
    token: str = Field(min_length=10, max_length=200)


@router.post("/token-info")
def token_info(body: Token):
    """What a one-time link is for (shown on the sign-in page before choosing a password). The token is sent in the
    body, so it is not written to address logs."""
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT kind, email, full_name FROM app_tokens WHERE token_hash = :t AND used_at IS NULL AND expires_at > CURRENT_TIMESTAMP"),
            {"t": _token_hash(body.token)}).first()
    if not row:
        raise HTTPException(status_code=410, detail="This link has expired or was already used. Ask your admin for a new one.")
    return dict(row._mapping)


class Accept(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(max_length=200)


@router.post("/accept")
def accept(body: Accept, request: Request, response: Response):
    """Use an invitation or reset link: set the password and sign in."""
    _check_strength(body.password)
    with engine.begin() as conn:
        row = conn.execute(text(
            "UPDATE app_tokens SET used_at = CURRENT_TIMESTAMP WHERE token_hash = :t AND used_at IS NULL "
            "AND expires_at > CURRENT_TIMESTAMP RETURNING kind, email, full_name, is_admin, permissions, user_id"),
            {"t": _token_hash(body.token)}).first()
        if not row:
            raise HTTPException(status_code=410, detail="This link has expired or was already used. Ask your admin for a new one.")
        if row.kind == "invite":
            try:
                user_id = conn.execute(text(
                    "INSERT INTO app_users (username, email, full_name, is_admin, permissions, password_hash) "
                    "VALUES (:e, :e, :n, :a, CAST(:p AS jsonb), :h) RETURNING user_id"),
                    {"e": row.email, "n": row.full_name, "a": row.is_admin, "p": json.dumps(row.permissions),
                     "h": hash_password(body.password)}).scalar_one()
            except IntegrityError as exc:
                raise HTTPException(status_code=409, detail="This email already has an account: use Forgot password") from exc
        else:
            user_id = row.user_id
            conn.execute(text("UPDATE app_users SET password_hash = :h, failed_logins = 0, locked_until = NULL WHERE user_id = :u"),
                         {"h": hash_password(body.password), "u": user_id})
            conn.execute(text("DELETE FROM app_sessions WHERE user_id = :u"), {"u": user_id})
        audit.log(conn, request, "user added" if row.kind == "invite" else "password", "app_users", user_id,
                  f"{row.email}: {'accepted the invitation' if row.kind == 'invite' else 'password reset by email link'}")
    _start_session(response, request, user_id)
    return {"signed_in": row.email, "kind": row.kind}


class Forgot(BaseModel):
    email: str = Field(min_length=3, max_length=200)


@router.post("/forgot")
def forgot(body: Forgot, request: Request, background: BackgroundTasks):
    """Email a reset link. The answer is the same whether or not the email exists."""
    email = body.email.strip().lower()
    base = _public_base(request, trusted=False)
    if base is None:
        log.warning("password reset not sent: set MTMS_PUBLIC_URL to the address people use to reach the system")
    with engine.begin() as conn:
        user = conn.execute(text("SELECT user_id, full_name FROM app_users WHERE (lower(email) = :e) AND active"), {"e": email}).first()
        recent = conn.execute(text(
            "SELECT COUNT(*) FROM app_tokens WHERE kind = 'reset' AND email = :e AND created_at > CURRENT_TIMESTAMP - INTERVAL '1 hour'"),
            {"e": email}).scalar()
        token = None
        if user and base and recent < 3:
            conn.execute(text("UPDATE app_tokens SET used_at = CURRENT_TIMESTAMP WHERE kind = 'reset' AND email = :e AND used_at IS NULL"),
                         {"e": email})  # an older, unused reset link stops working
            token = _new_token(conn, "reset", RESET_HOURS, email=email, user_id=user.user_id)
    if token:  # sent after the answer, so the answer takes the same time whether or not the email has an account
        background.add_task(
            _mail_link, email, f"Reset your {settings.app_name} password",
            "Someone asked to reset the password of your account. If it was you, open the link below.",
            f"{base}/login.html?reset={token}", "Choose a new password", RESET_HOURS)
    return {"ok": True, "message": "If this email has an account, a reset link is on its way."}


@router.get("/mail-status")
def mail_status(request: Request):
    _admin(request)
    from app.core.mailer import mail_mode

    return {"mode": mail_mode(), "from": os.getenv("MTMS_MAIL_FROM") if mail_mode() else None,
            "public_url": settings.public_url or None}


@router.delete("/users/{user_id}")
def delete_user(user_id: int, request: Request):
    admin = _admin(request)
    if user_id == admin["user_id"]:
        raise HTTPException(status_code=400, detail="You cannot delete yourself")
    with engine.begin() as conn:
        name = conn.execute(text("SELECT username FROM app_users WHERE user_id = :id"), {"id": user_id}).scalar()
        done = conn.execute(text("DELETE FROM app_users WHERE user_id = :id"), {"id": user_id}).rowcount
        if done:
            audit.log(conn, request, "user deleted", "app_users", user_id, name)
    if not done:
        raise HTTPException(status_code=404, detail="User not found")
    return {"deleted": user_id}
