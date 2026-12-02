import csv
from io import StringIO

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _project_with_findings() -> str:
    project_id = client.post("/api/projects", json={"name": "Report <demo>"}).json()["id"]
    documents = {
        "a.md": "# Retention\n\nUser data is retained for 30 days.",
        "b.md": "User data is retained for 30 days.",
        "old.md": "User data is retained for 90 days.\n\nMinimum password length = 8",
    }
    for filename, text in documents.items():
        client.post(
            f"/api/projects/{project_id}/sources",
            files={"file": (filename, text.encode(), "text/markdown")},
        )
    client.post(
        f"/api/projects/{project_id}/rules",
        json={"text": "Passwords must be at least 12 characters.", "severity": "CRITICAL"},
    )
    client.post(f"/api/projects/{project_id}/analyze")
    return project_id


def test_markdown_report_lists_issues_with_evidence() -> None:
    project_id = _project_with_findings()

    response = client.get(f"/api/projects/{project_id}/report")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    text = response.text
    assert text.startswith("# Consistency report: Report <demo>")
    assert "- Issues: 2" in text
    assert "### 1. Passwords must be at least … — CRITICAL" in text
    assert "| '30 days' | 2 | a.md, b.md |" in text
    assert '(a.md, section "Retention")' in text
    assert "[CRITICAL] Passwords must be at least 12 characters." in text


def test_html_report_escapes_content_and_is_downloadable() -> None:
    project_id = _project_with_findings()

    response = client.get(f"/api/projects/{project_id}/report", params={"format": "html", "download": True})

    assert response.headers["content-disposition"] == 'attachment; filename="consistency-report.html"'
    assert "Report &lt;demo&gt;" in response.text
    assert "<demo>" not in response.text


def test_csv_report_has_one_row_per_finding() -> None:
    project_id = _project_with_findings()
    findings = client.get(f"/api/projects/{project_id}/findings").json()

    rows = list(csv.DictReader(StringIO(client.get(
        f"/api/projects/{project_id}/report", params={"format": "csv"}
    ).text)))

    assert len(rows) == len(findings)
    assert {row["type"] for row in rows} == {"contradiction", "compliance_violation"}


def test_status_filter_limits_the_report() -> None:
    project_id = _project_with_findings()
    finding = client.get(f"/api/projects/{project_id}/findings").json()[0]
    client.patch(f"/api/projects/{project_id}/findings/{finding['id']}", json={"status": "dismissed"})

    data = client.get(
        f"/api/projects/{project_id}/report", params={"format": "json", "status": "dismissed"}
    ).json()

    assert data["summary"]["findings"] == 1
    assert data["status_filter"] == ["dismissed"]
    assert client.get(
        f"/api/projects/{project_id}/report", params={"status": "archived"}
    ).status_code == 400
    assert client.get(
        f"/api/projects/{project_id}/report", params={"format": "pdf"}
    ).status_code == 422
