import asyncio
import json
from io import BytesIO

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from app.cli import EXIT_FINDINGS, main
from app.services.ingestion.service import IngestionService
from app.services.parsing.parser import NoCheckableContent, parse_source
from app.services.storage.local import LocalSourceStorage

API_PY = '''
from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI()
PASSWORD_MIN_LENGTH = 8
SESSION_TIMEOUT_SECONDS = 30 * 60
ALLOWED_REGIONS = ["eu-west-1", "us-east-1"]
DEBUG = False
logger_name = "ignored: not a constant"


class Settings:
    MAX_UPLOAD_MB = 50


class NewUser(BaseModel):
    email: str
    username: str
    phone: str = Field(..., min_length=7)
    password: str = Field(min_length=8)
    nickname: str | None = None


@app.post("/users")
def create_user(user: NewUser):
    return {"id": 1}


@app.get("/users/{user_id}")
def read_user(user_id: int):
    return {"id": user_id}
'''

ROUTES_JS = """
export const MAX_RETRIES = 5;
const API_VERSION = "2.1";
const timeoutMs = 3000;  // lower-case: not a constant
router.post('/users', createUser);
app.get("/health", (req, res) => res.send("ok"));
"""


def test_python_constants_routes_and_models() -> None:
    lines = parse_source("api.py", API_PY.encode()).content.splitlines()

    for expected in [
        "PASSWORD_MIN_LENGTH = 8",
        "SESSION_TIMEOUT_SECONDS = 1800",
        "ALLOWED_REGIONS = eu-west-1, us-east-1",
        "DEBUG = false",
        "Settings.MAX_UPLOAD_MB = 50",
        "POST /users handler = create_user",
        "POST /users required fields = email, username, phone, password",
        "GET /users/{user_id} handler = read_user",
        "schema NewUser optional fields = nickname",
        "schema NewUser field password min length = 8",
        "schema NewUser field phone min length = 7",
    ]:
        assert expected in lines
    assert not any("logger_name" in line for line in lines)


def test_flask_style_routes_with_methods() -> None:
    code = '@app.route("/login", methods=["GET", "POST"])\ndef login():\n    pass\n'

    lines = [line for line in parse_source("views.py", code.encode()).content.splitlines() if line]

    assert lines == ["GET /login handler = login", "POST /login handler = login"]


def test_javascript_constants_and_routes() -> None:
    lines = [line for line in parse_source("server.js", ROUTES_JS.encode()).content.splitlines() if line]

    assert lines == ["MAX_RETRIES = 5", "API_VERSION = 2.1", "api routes = POST /users, GET /health"]


def test_code_without_facts_and_invalid_python() -> None:
    with pytest.raises(NoCheckableContent):
        parse_source("helpers.py", b"def add(a, b):\n    return a + b\n")
    with pytest.raises(ValueError, match="Python file could not be parsed: line 1"):
        parse_source("broken.py", b"def (:\n")


def test_code_constant_violates_a_rule_and_contradicts_documentation(tmp_path) -> None:
    service = IngestionService(
        f"sqlite:///{(tmp_path / 'code.db').as_posix()}", storage=LocalSourceStorage(tmp_path / "storage")
    )
    try:
        project = service.create_project("Docs vs code")
        for filename, text in {
            "api.py": API_PY,
            "README.md": "The session timeout is 15 minutes.",
        }.items():
            upload = UploadFile(file=BytesIO(text.encode()), filename=filename,
                                headers=Headers({"content-type": "text/plain"}))
            asyncio.run(service.ingest(project.id, upload))
        service.create_rule(project.id, "Passwords must be at least 12 characters.")

        service.analyze(project.id)
        pairs = {
            frozenset((f.claim_a.text, f.claim_b.text)): f.finding_type for f in service.list_findings(project.id)
        }
    finally:
        service.dispose()

    assert pairs[frozenset(("Passwords must be at least 12 characters.", "PASSWORD_MIN_LENGTH = 8"))] == "compliance_violation"
    assert pairs[frozenset(("Passwords must be at least 12 characters.", "schema NewUser field password min length = 8"))] == "compliance_violation"
    # The unit in the key makes 1800 comparable with "15 minutes": documentation drift.
    assert pairs[frozenset(("The session timeout is 15 minutes.", "SESSION_TIMEOUT_SECONDS = 1800"))] == "contradiction"


def test_units_in_keys_apply_to_bare_numbers() -> None:
    from app.services.claims.extractor import extract_claims

    claims = {c.text: c for c in extract_claims(
        "SESSION_TIMEOUT_SECONDS = 1800\nmaxUploadMB = 50\nretry_count = 3\nTTL_MS = 250", config=True
    )}

    assert (claims["SESSION_TIMEOUT_SECONDS = 1800"].dimension, claims["SESSION_TIMEOUT_SECONDS = 1800"].normalized_value) == ("duration", "1800")
    assert (claims["maxUploadMB = 50"].dimension, claims["maxUploadMB = 50"].normalized_value) == ("data_size", "50000000")
    assert claims["TTL_MS = 250"].normalized_value == "0.25"
    assert claims["retry_count = 3"].dimension == "number"


def test_cli_checks_code_and_skips_files_without_facts(tmp_path, capsys) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "settings.py").write_text("PASSWORD_MIN_LENGTH = 8\n", encoding="utf-8")
    (tmp_path / "src" / "helpers.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (tmp_path / "rules.txt").write_text("Passwords must be at least 12 characters.\n", encoding="utf-8")

    code = main(["check", str(tmp_path / "src"), "--rules", str(tmp_path / "rules.txt"), "--format", "json"])

    report = json.loads(capsys.readouterr().out)
    assert code == EXIT_FINDINGS
    assert report["summary"]["findings"] == 1
    assert [s["filename"] for s in report["sources"]] == ["settings.py"]
