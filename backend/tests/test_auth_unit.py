"""Sign-in helpers that need no database."""
import os

os.environ.setdefault("MTMS_DATABASE_URL", "postgresql+psycopg://postgres@localhost:5432/mtms_test")

from app.core import auth  # noqa: E402


def test_password_hash_round_trip():
    stored = auth.hash_password("correct horse 9")
    assert stored.startswith(f"pbkdf2-sha256${auth.ITERATIONS}$")
    assert auth.check_password("correct horse 9", stored)
    assert not auth.check_password("correct horse 8", stored)
    assert not auth.check_password("anything", "not a hash")


def test_two_hashes_of_one_password_differ():
    assert auth.hash_password("same password 1") != auth.hash_password("same password 1")


def test_old_hash_is_marked_for_upgrade():
    assert auth.needs_rehash("pbkdf2-sha256$240000$00$00")
    assert not auth.needs_rehash(auth.hash_password("new password 1"))


def test_weak_passwords_are_refused():
    import pytest
    from fastapi import HTTPException
    for weak in ("short1", "12345678", "onlyletters"):
        with pytest.raises(HTTPException):
            auth._check_strength(weak)
    auth._check_strength("letters and 1 number")


def test_pages_paths_and_levels(monkeypatch):
    monkeypatch.setattr(auth, "SECTIONS", [])
    monkeypatch.setattr(auth, "DEPARTMENTS", {})
    monkeypatch.setattr(auth, "PARENT", {})
    monkeypatch.setattr(auth, "PATH_DEPARTMENT", [])
    auth.register_pages("WORK", [("projects", "Projects"), ("reports", "Site reports")], parents={"reports": "projects"})
    auth.register_paths([("/api/projects", ("projects",)), ("/api/projects/reports", ("reports", "projects"))])
    assert auth.department_for_path("/api/projects/reports/4") == ("reports", "projects")   # the longer path wins
    assert auth.department_for_path("/api/projects/9") == ("projects",)
    assert auth.department_for_path("/api/unknown") is None                                  # nobody registered it: admin only
    clean = auth._clean_permissions({"projects": "view", "other": "edit"})
    assert clean == {"projects": "view", "reports": "view"}                                  # a new page takes its parent's setting
    user = {"is_admin": False, "permissions": clean}
    assert auth.can(user, "projects") and not auth.can(user, "projects", write=True)
    assert auth.can({"is_admin": True}, "projects", write=True)
    assert auth._clean_permissions({"projects": "owner"})["projects"] == "none"             # unknown level means no access


def test_file_rule_uses_the_real_folder(monkeypatch):
    monkeypatch.setattr(auth, "FILE_RULES", [])
    monkeypatch.setattr(auth, "FILE_DEFAULT", ("documents",))
    auth.register_file_rule("/hr/", ("people",))
    assert auth.department_for_file("D:\\Company\\HR\\passport.pdf") == ("people",)
    assert auth.department_for_file("/srv/company/tenders/a.pdf") == ("documents",)
