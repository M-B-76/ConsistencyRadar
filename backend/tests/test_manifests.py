import asyncio
from io import BytesIO

from fastapi import UploadFile
from starlette.datastructures import Headers

from app.services.ingestion.service import IngestionService
from app.services.parsing.parser import parse_source, source_type_for
from app.services.storage.local import LocalSourceStorage


def _lines(filename: str, text: str) -> list[str]:
    return [line for line in parse_source(filename, text.encode()).content.splitlines() if line]


def test_manifest_files_are_recognised() -> None:
    assert source_type_for("requirements.txt") == "manifest"
    assert source_type_for("requirements-dev.txt") == "manifest"
    assert source_type_for("frontend/package.json") == "manifest"
    assert source_type_for("pyproject.toml") == "manifest"
    assert source_type_for("settings.json") == "json"
    assert source_type_for("notes.txt") == "txt"


def test_requirements_txt() -> None:
    text = "# web\nFastAPI>=0.115,<1.0\nuvicorn[standard] == 0.30.1  # server\nrequests; python_version<'3.12'\n-r base.txt\n"

    assert _lines("requirements.txt", text) == [
        "dependency fastapi = >=0.115,<1.0",
        "dependency uvicorn = ==0.30.1",
        "dependency requests = any version",
    ]


def test_package_json() -> None:
    text = '{"name": "web", "version": "1.2.0", "engines": {"node": ">=20"}, ' \
           '"dependencies": {"React": "^18.2.0"}, "devDependencies": {"vite": "5.0.0"}}'

    assert _lines("package.json", text) == [
        "package name = web", "package version = 1.2.0", "runtime node = >=20",
        "dependency react = ^18.2.0", "dev dependency vite = 5.0.0",
    ]


def test_pyproject_pep621_and_poetry() -> None:
    pep621 = '[project]\nname = "radar"\nrequires-python = ">=3.11"\ndependencies = ["fastapi>=0.115", "SQLAlchemy>=2.0"]\n' \
             '[project.optional-dependencies]\ndev = ["pytest>=8"]\n'
    poetry = '[tool.poetry]\nname = "radar"\n[tool.poetry.dependencies]\npython = "^3.10"\nhttpx = {version = "^0.27"}\n'

    assert _lines("pyproject.toml", pep621) == [
        "package name = radar", "runtime python = >=3.11",
        "dependency fastapi = >=0.115", "dependency sqlalchemy = >=2.0",
        "optional dependency pytest = >=8",
    ]
    assert _lines("pyproject.toml", poetry) == [
        "package name = radar", "runtime python = ^3.10", "dependency httpx = ^0.27",
    ]


def test_manifests_pinning_different_versions_conflict(tmp_path) -> None:
    service = IngestionService(
        f"sqlite:///{(tmp_path / 'manifest.db').as_posix()}", storage=LocalSourceStorage(tmp_path / "storage")
    )
    try:
        project = service.create_project("Pins")
        for filename, text in {
            "api/requirements.txt": "fastapi==0.115.0\nhttpx==0.27.0\n",
            "worker/requirements.txt": "fastapi==0.110.0\nhttpx==0.27.0\n",
        }.items():
            upload = UploadFile(file=BytesIO(text.encode()), filename=filename,
                                headers=Headers({"content-type": "text/plain"}))
            asyncio.run(service.ingest(project.id, upload))
        service.analyze(project.id)
        findings = service.list_findings(project.id)
    finally:
        service.dispose()

    assert [{f.claim_a.value, f.claim_b.value} for f in findings] == [{"==0.115.0", "==0.110.0"}]


def test_version_specifiers_are_text_values() -> None:
    from app.services.claims.extractor import extract_claims

    claims = extract_claims("dependency fastapi = >=0.115,<1.0\ndependency react = ^18.2.0", config=True)

    assert [(c.value_kind, c.normalized_value) for c in claims] == [("text", ">=0.115,<1.0"), ("text", "^18.2.0")]
