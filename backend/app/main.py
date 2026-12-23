"""The application: sign-in on every data call, per-page permissions, audit line for every save.

Modules add their own routers and register their pages and paths with app.core.auth at start-up.
A path that no module registered is open to admins only.
"""
from pathlib import Path
import logging
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError

from app.core import audit, auth, migrate
from app.core.config import settings

log = logging.getLogger(__name__)

try:  # database structure changes are versioned files in backend/migrations, applied once at start
    migrate.run()
except Exception:  # noqa: BLE001 - without a database the pages still explain what is wrong
    log.exception("migrations not applied")

app = FastAPI(title="Microtunnel management system", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(auth.router)

# reachable without signing in: the sign-in endpoints (the pages themselves hold no data)
PUBLIC_API = {"/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/setup", "/api/auth/logout",
              "/api/auth/accept", "/api/auth/forgot", "/api/auth/token-info"}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
READ_ONLY_POSTS: set[str] = set()   # a module adds a POST that only reads (e.g. a file sent to be read)
AUDIT_SKIP: tuple[str, ...] = ("/api/auth/",)   # paths that write their own readable audit line (sign-in code does); modules add theirs
# Files are closed to everyone but admins until a module serves them and checks auth.department_for_file on the
# resolved path. That module then sets this to True.
FILES_CHECKED_BY_ROUTE = False
# A module may set this to turn a non-admin DELETE into a request that waits for approval: f(request, path) -> dict
DELETE_REQUEST = None


def _deny(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


def _same_origin(request: Request) -> bool:
    """A save sent by a page of another site is refused (the session cookie is SameSite=Lax; this is the second lock)."""
    origin = request.headers.get("origin")
    if not origin or origin == "null":
        return origin is None
    allowed = {(request.headers.get("host") or "").lower()}
    if settings.public_url:  # behind a proxy that rewrites Host, the configured address is the one pages are opened on
        allowed.add(urlsplit(settings.public_url).netloc.lower())
    return urlsplit(origin).netloc.lower() in allowed


@app.middleware("http")
async def require_login(request: Request, call_next):
    """Every data call and every file needs a signed-in user with rights to that page."""
    path = request.url.path
    is_write = request.method in WRITE_METHODS
    if is_write and path.startswith("/api/") and not _same_origin(request):
        return _deny(403, "This request did not come from the system's own pages")
    if path.startswith(("/api/", "/files/")) and path not in PUBLIC_API:
        try:
            user = auth.user_for_request(request)
        except SQLAlchemyError:
            return _deny(503, "Database not available")
        if user is None:
            return _deny(401, "Please sign in")
        request.state.user = user
        write = is_write and path not in READ_ONLY_POSTS
        pages = auth.department_for_path(path)
        if path.startswith(auth.ADMIN_ONLY):
            if not user["is_admin"]:
                return _deny(403, "Only an admin can do this")
        elif path.startswith("/files/"):
            if not FILES_CHECKED_BY_ROUTE and not user["is_admin"]:
                return _deny(403, "You do not have access to this file")
        elif path.startswith(auth.ANY_USER):
            pass
        elif pages is None:
            if not user["is_admin"]:
                return _deny(403, "Only an admin can do this")
        elif not any(auth.can(user, page, write) for page in pages):
            return _deny(403, f"Your account cannot {'change' if write else 'see'} this page. Ask an admin.")
        elif request.method == "DELETE" and not user["is_admin"]:
            if DELETE_REQUEST is None:
                return _deny(403, "Only an admin can delete")
            return JSONResponse(DELETE_REQUEST(request, path), status_code=202)
    response = await call_next(request)
    if (is_write and path.startswith("/api/") and path not in READ_ONLY_POSTS and response.status_code < 400
            and not path.startswith(AUDIT_SKIP)):
        try:  # who and when, for pages that save through their own routes
            audit.log(None, request, {"POST": "saved", "PUT": "saved", "PATCH": "changed", "DELETE": "deleted"}[request.method],
                      path.split("/")[2] if path.count("/") > 1 else None, None, f"{request.method} {path}", None, path)
        except Exception:  # noqa: BLE001 - the log must never break a save
            pass
    if path.startswith(("/api/", "/files/")):
        response.headers["Cache-Control"] = "no-store"  # data and documents are not kept in shared caches
    else:
        response.headers["Cache-Control"] = "no-cache"  # pages and scripts: always check for the newest version
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "same-origin")   # one-time links are never sent to other sites
    return response


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
if frontend_dir.is_dir():
    app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")
