import pytest
from fastapi.testclient import TestClient

from app.api.routes import ingestion_service
from app.cli import EXIT_OK, main
from app.main import app
from app.services import accounts

PASSWORD = "correct-horse-battery"


@pytest.fixture
def users_mode(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "users")


def _create(username: str, admin: bool = False) -> None:
    with ingestion_service.sessions() as session:
        if not session.query(accounts.User).filter_by(username=username).first():
            accounts.create_user(session, username, PASSWORD, is_admin=admin)
            session.commit()


def _client(username: str) -> TestClient:
    client = TestClient(app)
    response = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return client


def test_password_hashing() -> None:
    stored = accounts.hash_password(PASSWORD)

    assert stored.startswith("scrypt$") and PASSWORD not in stored
    assert accounts.verify_password(PASSWORD, stored)
    assert not accounts.verify_password("wrong-password!", stored)
    with pytest.raises(accounts.AccountError, match="at least 10"):
        accounts.hash_password("short")


def test_sign_in_is_required_and_wrong_passwords_fail(users_mode) -> None:
    _create("alice")
    anonymous = TestClient(app)

    assert anonymous.get("/api/projects").status_code == 401
    assert anonymous.get("/api/projects").json()["detail"]["auth"] == "users"
    assert anonymous.post("/api/auth/login", json={"username": "alice", "password": "nope-nope-nope"}).status_code == 401
    assert anonymous.get("/health").status_code == 200  # probes stay public

    alice = _client("alice")
    assert alice.get("/api/auth/me").json()["user"]["username"] == "alice"
    assert "radar_user" in alice.cookies


def test_projects_are_private_to_members_and_roles_are_enforced(users_mode) -> None:
    _create("owner1")
    _create("viewer1")
    _create("stranger1")
    owner = _client("owner1")
    project = owner.post("/api/projects", json={"name": "Private project"}).json()
    pid = project["id"]
    owner.post(f"/api/projects/{pid}/sources", files={"file": ("a.md", b"User data is retained for 30 days.", "text/markdown")})

    stranger = _client("stranger1")
    assert pid not in [p["id"] for p in stranger.get("/api/projects").json()]
    assert stranger.get(f"/api/projects/{pid}/documents").status_code == 404  # existence not revealed

    assert owner.put(f"/api/projects/{pid}/members", json={"username": "viewer1", "role": "viewer"}).status_code == 200
    viewer = _client("viewer1")
    assert viewer.get(f"/api/projects/{pid}/documents").status_code == 200
    upload = viewer.post(f"/api/projects/{pid}/sources", files={"file": ("b.md", b"Logs are kept 9 days.", "text/markdown")})
    assert upload.status_code == 403 and "editor" in upload.json()["detail"]
    assert viewer.delete(f"/api/projects/{pid}").status_code == 403
    assert viewer.put(f"/api/projects/{pid}/members", json={"username": "stranger1", "role": "owner"}).status_code == 403

    members = {m["username"]: m["role"] for m in owner.get(f"/api/projects/{pid}/members").json()}
    assert members == {"owner1": "owner", "viewer1": "viewer"}


def test_last_owner_cannot_be_removed_and_admin_sees_everything(users_mode) -> None:
    _create("solo")
    _create("root", admin=True)
    solo = _client("solo")
    pid = solo.post("/api/projects", json={"name": "Solo"}).json()["id"]
    solo_id = solo.get("/api/auth/me").json()["user"]["id"]

    response = solo.delete(f"/api/projects/{pid}/members/{solo_id}")
    assert response.status_code == 400 and "at least one owner" in response.json()["detail"]

    admin = _client("root")
    assert pid in [p["id"] for p in admin.get("/api/projects").json()]
    assert admin.get(f"/api/projects/{pid}/documents").status_code == 200
    assert admin.get("/api/quality").status_code == 200
    assert solo.get("/api/quality").status_code == 403
    assert admin.post("/api/users", json={"username": "newbie", "password": PASSWORD}).status_code == 201
    assert solo.post("/api/users", json={"username": "nope", "password": PASSWORD}).status_code == 403


def test_bearer_token_and_logout(users_mode) -> None:
    _create("api-user")
    token = TestClient(app).post("/api/auth/login", json={"username": "api-user", "password": PASSWORD}).json()["token"]
    client = TestClient(app)

    assert client.get("/api/projects", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert client.get("/api/projects", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_other_modes_are_unchanged() -> None:
    assert TestClient(app).get("/api/auth/me").json() == {"auth_mode": "none", "user": None}
    assert TestClient(app).get("/api/projects").status_code == 200


def test_create_user_cli(monkeypatch, capsys) -> None:
    monkeypatch.setenv("NEW_ADMIN_PASSWORD", PASSWORD)

    code = main(["create-user", "cli-admin", "--admin", "--password-env", "NEW_ADMIN_PASSWORD"])

    assert code == EXIT_OK
    assert "Created administrator 'cli-admin'" in capsys.readouterr().out
    assert main(["create-user", "cli-admin", "--password-env", "NEW_ADMIN_PASSWORD"]) != EXIT_OK
