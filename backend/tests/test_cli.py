import json

from app.cli import EXIT_ERROR, EXIT_FINDINGS, EXIT_OK, main


def _write(folder, files: dict[str, str]):
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def test_check_fails_on_high_findings_and_reports_them(tmp_path, capsys) -> None:
    _write(tmp_path, {
        "docs/policy.md": "User data is retained for 30 days.",
        "docs/faq/retention.md": "User data is retained for 90 days.",
    })

    code = main(["check", str(tmp_path / "docs")])

    output = capsys.readouterr().out
    assert code == EXIT_FINDINGS
    assert "Checked 2 file(s): 1 issue(s), 1 finding(s)." in output
    assert "[HIGH] User data is retained for …" in output
    assert "faq/retention.md: User data is retained for 90 days." in output


def test_fail_on_threshold_and_never(tmp_path, capsys) -> None:
    _write(tmp_path, {
        "a.md": "The maximum upload size is 10 MB.",
        "b.md": "The maximum upload size is 50 MB.",
    })

    assert main(["check", str(tmp_path)]) == EXIT_OK  # MEDIUM is below the default HIGH
    assert main(["check", str(tmp_path), "--fail-on", "MEDIUM"]) == EXIT_FINDINGS
    assert main(["check", str(tmp_path), "--fail-on", "never"]) == EXIT_OK


def test_rules_file_with_severity_tags_comments_and_invalid_lines(tmp_path, capsys) -> None:
    _write(tmp_path, {
        "docs/config.md": "Minimum password length = 8",
        "rules.txt": "# security rules\n[CRITICAL] Passwords must be at least 12 characters.\n\nBe nice.\n",
    })

    code = main(["check", str(tmp_path / "docs"), "--rules", str(tmp_path / "rules.txt"), "--fail-on", "CRITICAL"])

    output = capsys.readouterr().out
    assert code == EXIT_FINDINGS
    assert "rules.txt:4: Could not find a checkable value" in output
    assert "[CRITICAL] Passwords must be at least …" in output
    assert "(rule)" in output


def test_same_filename_in_different_folders_is_not_a_new_version(tmp_path, capsys) -> None:
    _write(tmp_path, {
        "team-a/README.md": "User data is retained for 30 days.",
        "team-b/README.md": "User data is retained for 90 days.",
    })

    assert main(["check", str(tmp_path)]) == EXIT_FINDINGS
    assert "team-b/README.md" in capsys.readouterr().out


def test_hidden_folders_and_unsupported_files_are_skipped(tmp_path, capsys) -> None:
    _write(tmp_path, {
        ".git/notes.md": "User data is retained for 90 days.",
        "policy.md": "User data is retained for 30 days.",
        "script.py": "RETENTION_DAYS = 90",
    })

    assert main(["check", str(tmp_path)]) == EXIT_OK
    assert "Checked 1 file(s)" in capsys.readouterr().out


def test_json_output_to_file(tmp_path, capsys) -> None:
    _write(tmp_path, {"a.md": "User data is retained for 30 days.", "b.md": "User data is retained for 90 days."})
    report = tmp_path / "report.json"

    main(["check", str(tmp_path / "a.md"), str(tmp_path / "b.md"), "--format", "json", "--output", str(report)])

    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["summary"]["findings"] == 1


def test_no_supported_files_is_an_error(tmp_path, capsys) -> None:
    _write(tmp_path, {"notes.xyz": "nothing"})

    assert main(["check", str(tmp_path)]) == EXIT_ERROR
    assert "No supported files found" in capsys.readouterr().err
