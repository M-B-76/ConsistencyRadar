import asyncio
from io import BytesIO

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from app.cli import EXIT_FINDINGS, main
from app.services.claims.extractor import extract_claims
from app.services.ingestion.service import IngestionService
from app.services.parsing.parser import parse_source, source_type_for
from app.services.storage.local import LocalSourceStorage

OPENAPI = """
openapi: 3.0.3
info: {title: Users API, version: 2.1.0}
components:
  securitySchemes:
    bearerAuth: {type: http, scheme: bearer, bearerFormat: JWT}
  schemas:
    NewUser:
      type: object
      required: [email, username, phone]
      properties:
        email: {type: string, format: email}
        username: {type: string}
        phone: {type: string}
        password: {type: string, minLength: 8}
security:
  - bearerAuth: []
paths:
  /users:
    post:
      requestBody:
        content:
          application/json:
            schema: {$ref: '#/components/schemas/NewUser'}
      responses: {'201': {description: created}, '400': {description: invalid}}
"""


@pytest.fixture
def service(tmp_path):
    service = IngestionService(
        f"sqlite:///{(tmp_path / 'config.db').as_posix()}", storage=LocalSourceStorage(tmp_path / "storage")
    )
    yield service
    service.dispose()


def _upload(service, project_id, filename, text):
    upload = UploadFile(file=BytesIO(text.encode()), filename=filename,
                        headers=Headers({"content-type": "application/octet-stream"}))
    return asyncio.run(service.ingest(project_id, upload))


def test_source_types_include_dotenv_variants() -> None:
    assert source_type_for(".env") == "env"
    assert source_type_for("config/.env.production") == "env"
    assert source_type_for("settings.yml") == "yaml"
    assert source_type_for("setup.cfg") == "ini"
    assert source_type_for("main.py") == "code"
    assert source_type_for("logo.png") is None


def test_yaml_is_flattened_into_key_value_lines_with_sections() -> None:
    parsed = parse_source("app.yaml", b"auth:\n  password:\n    minLength: 8\n  methods: [oauth2, saml]\ndatabase:\n  engine: mysql\n")

    assert parsed.content.split("\n\n") == [
        "auth.password.minLength = 8\nauth.methods = oauth2, saml",
        "database.engine = mysql",
    ]
    assert parsed.section_at(parsed.content.index("database")) == "database"


def test_secrets_are_redacted() -> None:
    env = (
        "# comment\nexport API_KEY='abc123'\nDB_PASSWORD=hunter2\nPASSWORD_MIN_LENGTH=12\n"
        "DATABASE_URL=postgres://admin:s3cret@db.internal/app\nDEBUG=false\n"
    )

    content = parse_source(".env", env.encode()).content

    assert "abc123" not in content and "hunter2" not in content and "s3cret" not in content
    assert "API_KEY = [redacted]" in content
    assert "PASSWORD_MIN_LENGTH = 12" in content  # numbers are not secrets
    assert "DATABASE_URL = postgres://[redacted]@db.internal/app" in content


def test_json_toml_and_ini_are_supported() -> None:
    assert parse_source("a.json", b'{"retention": {"days": 30}}').content == "retention.days = 30"
    assert parse_source("a.toml", b"[retention]\ndays = 30\n").content == "retention.days = 30"
    assert parse_source("a.ini", b"[retention]\ndays = 30\n").content == "retention.days = 30"
    with pytest.raises(ValueError, match="JSON file could not be parsed"):
        parse_source("bad.json", b"{not json")


def test_config_claims_read_bounds_and_text_values() -> None:
    claims = {c.text: c for c in extract_claims(
        "auth.password.minLength = 8\nsession.max_idle_minutes = 30\ndatabase.engine = mysql", config=True
    )}

    assert claims["auth.password.minLength = 8"].bound == "min"
    assert set(claims["auth.password.minLength = 8"].key_terms) == {"auth", "password", "min", "length"}
    assert claims["session.max_idle_minutes = 30"].bound == "max"
    engine = claims["database.engine = mysql"]
    assert (engine.value_kind, engine.normalized_value) == ("text", "mysql")
    # Outside config files, a "key: value" sentence without a number is not a claim.
    assert extract_claims("Note: be careful with this setting.") == []


def test_openapi_is_summarised_per_operation() -> None:
    parsed = parse_source("openapi.yaml", OPENAPI.encode())

    assert parsed.detected_type == "openapi"
    lines = parsed.content.splitlines()
    assert "POST /users required fields = email, username, phone" in lines
    assert "POST /users accepted fields = email, username, phone, password" in lines
    assert "POST /users responses = 201, 400" in lines
    assert "schema NewUser field password min length = 8" in lines
    assert not any(line.startswith("POST /users field") for line in lines)  # listed once, under the schema
    assert "security scheme bearerAuth = http bearer JWT" in lines
    assert "api authentication = bearerAuth" in lines


def test_config_value_violates_a_rule_and_contradicts_another_config(service) -> None:
    project = service.create_project("Config")
    source = _upload(service, project.id, "openapi.yaml", OPENAPI)
    _upload(service, project.id, "prod.yaml", "database:\n  engine: mysql\n")
    _upload(service, project.id, "staging.yaml", "database:\n  engine: postgresql\n")
    service.create_rule(project.id, "Passwords must be at least 12 characters.")

    service.analyze(project.id)
    findings = service.list_findings(project.id)

    assert source.source_type == "openapi"
    violations = [f for f in findings if f.finding_type == "compliance_violation"]
    assert [v.claim_b.text for v in violations] == ["schema NewUser field password min length = 8"]
    contradiction = next(f for f in findings if f.finding_type == "contradiction")
    assert {contradiction.claim_a.value, contradiction.claim_b.value} == {"mysql", "postgresql"}


def test_cli_skips_dependency_folders_and_lock_files(tmp_path, capsys) -> None:
    for name, text in {
        "config/app.yaml": "retention:\n  days: 30\n",
        "config/old.yaml": "retention:\n  days: 90\n",
        "node_modules/pkg/config.json": '{"retention": {"days": 7}}',
        "package-lock.json": '{"lockfileVersion": 3}',
    }.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    code = main(["check", str(tmp_path), "--fail-on", "LOW"])

    output = capsys.readouterr().out
    assert code == EXIT_FINDINGS
    assert "Checked 2 file(s)" in output
    assert "node_modules" not in output


def test_differently_named_settings_are_not_compared(service) -> None:
    project = service.create_project("Keys")
    _upload(service, project.id, "openapi.yaml", OPENAPI)

    service.analyze(project.id)

    # "required fields" and "accepted fields" list different values but are different settings.
    assert service.list_findings(project.id) == []
