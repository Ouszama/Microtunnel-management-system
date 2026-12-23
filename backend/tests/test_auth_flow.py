"""Sign-in from end to end on a real PostgreSQL test database.

Set MTMS_TEST_DATABASE_URL to an EMPTY test database (its core tables are dropped and made again). Without it these
tests are skipped. Never point it at a database that holds real users.
"""
import os

import pytest

URL = os.environ.get("MTMS_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="MTMS_TEST_DATABASE_URL is not set")
if URL:
    os.environ["MTMS_DATABASE_URL"] = URL
    os.environ["MTMS_PUBLIC_URL"] = "https://system.example.com"

ADMIN = {"username": "admin", "password": "first admin 1"}
ORIGIN = {"origin": "http://testserver"}


@pytest.fixture(scope="module")
def app_and_mail():
    from sqlalchemy import text
    from app.core import auth, mailer
    from app.core.database import engine
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS app_tokens, app_sessions, app_users, audit_log, delete_requests, schema_migrations CASCADE"))
    from app.main import app
    from app.core import migrate
    migrate.run()
    sent = []
    mailer.send_mail = lambda to, subject, text_body, html_body, *a, **k: sent.append((to, subject, text_body, html_body))
    auth.register_pages("WORK", [("projects", "Projects")])
    auth.register_paths([("/api/projects", ("projects",))])

    # the test adds a small module after start-up: its routes must come before the catch-all that serves the pages
    pages = [r for r in app.router.routes if getattr(r, "name", None) == "frontend"]
    for route in pages:
        app.router.routes.remove(route)

    @app.get("/api/projects")
    def read_projects():
        return {"items": []}

    @app.post("/api/projects")
    def save_project():
        return {"saved": True}

    @app.delete("/api/projects/{pid}")
    def delete_project(pid: int):
        return {"deleted": pid}

    @app.get("/api/unregistered")
    def unregistered():
        return {"ok": True}

    app.router.routes.extend(pages)
    return app, sent


def client(app):
    from fastapi.testclient import TestClient
    return TestClient(app, headers=ORIGIN)


def test_everything_needs_sign_in(app_and_mail):
    app, _ = app_and_mail
    c = client(app)
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/projects").status_code == 401
    assert c.get("/api/auth/users").status_code == 401
    assert c.get("/api/auth/status").json() == {"needs_setup": True, "user": None}   # no page list for anonymous callers
    assert c.get("/files/company/any.pdf").status_code == 401


def test_first_admin_only_once(app_and_mail):
    app, _ = app_and_mail
    c = client(app)
    assert c.post("/api/auth/setup", json={**ADMIN, "password": "weak"}).status_code == 400
    assert c.post("/api/auth/setup", json=ADMIN).status_code == 200
    cookie = c.cookies.get("mtms_session")
    assert cookie and "httponly" in c.post("/api/auth/login", json=ADMIN).headers["set-cookie"].lower()
    assert client(app).post("/api/auth/setup", json={"username": "second", "password": "second admin 1"}).status_code == 409
    assert c.get("/api/unregistered").status_code == 200   # admin


def test_only_hashes_are_stored(app_and_mail):
    from sqlalchemy import text
    from app.core.database import engine
    app, _ = app_and_mail
    c = client(app)
    c.post("/api/auth/login", json=ADMIN)
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT password_hash FROM app_users WHERE username = 'admin'")).scalar()
        tokens = [r[0] for r in conn.execute(text("SELECT token_hash FROM app_sessions"))]
    assert ADMIN["password"] not in stored and stored.startswith("pbkdf2-sha256$")
    assert c.cookies.get("mtms_session") not in tokens and all(len(t) == 64 for t in tokens)


def test_permissions_view_edit_and_admin_only(app_and_mail):
    app, _ = app_and_mail
    admin = client(app)
    admin.post("/api/auth/login", json=ADMIN)
    for name, level in (("viewer", "view"), ("editor", "edit"), ("nobody", "none")):
        assert admin.post("/api/auth/users", json={"username": name, "password": "user pass 1", "permissions": {"projects": level}}).status_code == 200
    viewer, editor, nobody = client(app), client(app), client(app)
    for c, name in ((viewer, "viewer"), (editor, "editor"), (nobody, "nobody")):
        assert c.post("/api/auth/login", json={"username": name, "password": "user pass 1"}).status_code == 200
    assert nobody.get("/api/projects").status_code == 403
    assert viewer.get("/api/projects").status_code == 200
    assert viewer.post("/api/projects").status_code == 403
    assert editor.post("/api/projects").status_code == 200
    assert editor.delete("/api/projects/1").status_code == 403      # deleting is for admins unless a module adds approvals
    assert admin.delete("/api/projects/1").status_code == 200
    for c in (viewer, editor, nobody):
        assert c.get("/api/unregistered").status_code == 403         # a path nobody registered is admin only
        assert c.get("/api/auth/users").status_code == 403
        assert c.post("/api/auth/users", json={"username": "x1", "password": "user pass 1", "is_admin": True}).status_code == 403
        assert c.patch("/api/auth/users/1", json={"is_admin": False}).status_code == 403


def test_save_from_another_site_is_refused(app_and_mail):
    from fastapi.testclient import TestClient
    app, _ = app_and_mail
    c = TestClient(app, headers={"origin": "https://other.example"})
    assert c.post("/api/auth/login", json=ADMIN).status_code == 403
    signed = client(app)
    signed.post("/api/auth/login", json=ADMIN)
    assert signed.post("/api/projects", headers={"origin": "https://other.example"}).status_code == 403


def test_saves_are_written_to_the_audit_trail(app_and_mail):
    from sqlalchemy import text
    from app.core.database import engine
    app, _ = app_and_mail
    c = client(app)
    c.post("/api/auth/login", json=ADMIN)
    c.post("/api/projects")
    with engine.connect() as conn:
        row = conn.execute(text("SELECT username, action, path FROM audit_log ORDER BY log_id DESC LIMIT 1")).first()
    assert tuple(row) == ("admin", "saved", "/api/projects")


def test_wrong_passwords_lock_the_account(app_and_mail):
    from sqlalchemy import text
    from app.core import auth
    from app.core.database import engine
    app, _ = app_and_mail
    admin = client(app)
    admin.post("/api/auth/login", json=ADMIN)
    admin.post("/api/auth/users", json={"username": "locktest", "password": "user pass 1"})
    c = client(app)
    right, wrong = {"username": "locktest", "password": "user pass 1"}, {"username": "locktest", "password": "wrong pass 1"}
    answers = [c.post("/api/auth/login", json=wrong) for _ in range(auth.MAX_FAILED)]
    locked = c.post("/api/auth/login", json=right)                    # the right password does not open a locked account
    unknown = c.post("/api/auth/login", json={"username": "no such user", "password": "wrong pass 1"})
    # one answer for wrong password, locked account and unknown name: it does not say which usernames exist
    assert {(r.status_code, r.text) for r in answers + [locked, unknown]} == {(401, answers[0].text)}
    with engine.begin() as conn:                                      # the 15 minutes pass
        conn.execute(text("UPDATE app_users SET locked_until = CURRENT_TIMESTAMP - INTERVAL '1 second' WHERE username = 'locktest'"))
    assert c.post("/api/auth/login", json=wrong).status_code == 401   # one typo after the lock ran out ...
    assert c.post("/api/auth/login", json=right).status_code == 200   # ... does not lock the account again
    for _ in range(auth.MAX_FAILED):
        c.post("/api/auth/login", json=wrong)
    assert c.post("/api/auth/login", json=right).status_code == 401
    uid = next(u["user_id"] for u in admin.get("/api/auth/users").json()["items"] if u["username"] == "locktest")
    assert admin.patch(f"/api/auth/users/{uid}", json={"active": True}).status_code == 200   # an admin edit unlocks
    assert c.post("/api/auth/login", json=right).status_code == 200


def test_user_changes_are_in_the_audit_trail(app_and_mail):
    from sqlalchemy import text
    from app.core.database import engine
    app, _ = app_and_mail
    admin = client(app)
    admin.post("/api/auth/login", json=ADMIN)
    uid = admin.post("/api/auth/users", json={"username": "audited", "password": "user pass 1"}).json()["created"]
    assert admin.patch(f"/api/auth/users/{uid}", json={"is_admin": None, "active": None}).status_code == 400   # nothing to update, no crash
    admin.patch(f"/api/auth/users/{uid}", json={"is_admin": True, "password": "another pass 2"})
    admin.delete(f"/api/auth/users/{uid}")
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT username, action, summary, changes::text FROM audit_log WHERE table_name = 'app_users' AND record_id = :u ORDER BY log_id"), {"u": uid}).all()
    assert [(r[0], r[1]) for r in rows] == [("admin", "user added"), ("admin", "user changed"), ("admin", "user deleted")]
    assert "is_admin" in rows[1][2] and "password" in rows[1][2]
    assert "another pass 2" not in str(rows) and "pbkdf2" not in str(rows)   # neither a password nor its hash is logged


def test_files_are_closed_until_a_module_checks_them(app_and_mail):
    app, _ = app_and_mail
    admin, editor = client(app), client(app)
    admin.post("/api/auth/login", json=ADMIN)
    editor.post("/api/auth/login", json={"username": "editor", "password": "user pass 1"})
    assert editor.get("/files/company/any.pdf").status_code == 403
    assert admin.get("/files/company/any.pdf").status_code == 404     # allowed through; no file route in the core


def test_sign_out_and_disabled_user(app_and_mail):
    app, _ = app_and_mail
    admin = client(app)
    admin.post("/api/auth/login", json=ADMIN)
    c = client(app)
    c.post("/api/auth/login", json={"username": "viewer", "password": "user pass 1"})
    assert c.get("/api/auth/me").status_code == 200
    uid = next(u["user_id"] for u in admin.get("/api/auth/users").json()["items"] if u["username"] == "viewer")
    admin.patch(f"/api/auth/users/{uid}", json={"active": False})
    assert c.get("/api/auth/me").status_code == 401                  # signed out everywhere at once
    assert c.post("/api/auth/login", json={"username": "viewer", "password": "user pass 1"}).status_code == 401
    admin.post("/api/auth/logout")
    assert admin.get("/api/auth/me").status_code == 401


def test_invite_and_reset_links(app_and_mail):
    app, sent = app_and_mail
    admin = client(app)
    admin.post("/api/auth/login", json=ADMIN)
    sent.clear()
    r = admin.post("/api/auth/invite", json={"email": "new.person@example.com", "full_name": "<b>New</b>", "permissions": {"projects": "view"}})
    assert r.status_code == 200 and r.json()["link"].startswith("https://system.example.com/login.html?invite=")
    assert "<b>New</b>" not in sent[-1][3]                           # names are escaped in the HTML mail
    token = r.json()["link"].split("invite=")[1]
    c = client(app)
    assert c.post("/api/auth/token-info", json={"token": token}).json()["kind"] == "invite"
    assert c.get(f"/api/auth/token/{token}").status_code == 401       # no token in an address any more
    assert c.post("/api/auth/accept", json={"token": token, "password": "invited pass 1"}).status_code == 200
    assert c.get("/api/projects").status_code == 200
    assert client(app).post("/api/auth/accept", json={"token": token, "password": "invited pass 2"}).status_code == 410   # once only

    sent.clear()
    anyone = client(app)
    # a forged Host header must not reach the emailed link
    same = anyone.post("/api/auth/forgot", json={"email": "new.person@example.com"}, headers={"host": "evil.example", "origin": "http://evil.example"})
    unknown = anyone.post("/api/auth/forgot", json={"email": "nobody@example.com"})
    assert same.json() == unknown.json() and len(sent) == 1          # same answer whether the email exists or not
    assert "https://system.example.com/login.html?reset=" in sent[0][2] and "evil.example" not in sent[0][2]
    first = sent[0][2].split("reset=")[1].split()[0]
    anyone.post("/api/auth/forgot", json={"email": "new.person@example.com"})
    second = sent[1][2].split("reset=")[1].split()[0]
    assert anyone.post("/api/auth/accept", json={"token": first, "password": "reset pass 1"}).status_code == 410   # the older link is dead
    assert anyone.post("/api/auth/accept", json={"token": second, "password": "reset pass 1"}).status_code == 200
    assert c.get("/api/auth/me").status_code == 401                  # the old session ended with the reset
    assert client(app).post("/api/auth/login", json={"username": "new.person@example.com", "password": "reset pass 1"}).status_code == 200
