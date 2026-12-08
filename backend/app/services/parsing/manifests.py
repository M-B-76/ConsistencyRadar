"""Read dependency manifests as one line per dependency or runtime requirement.

Documentation often states versions ("requires Node 18", "built on FastAPI
0.110"). Manifests declare them. Each declaration becomes a line such as
``dependency fastapi = >=0.115,<1.0`` or ``runtime python = >=3.11``, so the
two can be compared, and two manifests pinning different versions of the same
package conflict.

Supported: ``requirements*.txt``, ``package.json``, ``pyproject.toml``
(PEP 621 and Poetry).
"""

from __future__ import annotations

import json
from pathlib import PurePath
import re
import tomllib

from app.services.parsing.config import ConfigParseError, _join_groups, _line

_REQUIREMENT = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?\s*(.*?)\s*(?:;.*)?$")


def manifest_kind(filename: str) -> str | None:
    name = PurePath(filename).name.lower()
    if name == "package.json":
        return "package.json"
    if name == "pyproject.toml":
        return "pyproject"
    if re.fullmatch(r"requirements([-_.][\w.-]+)?\.txt", name):
        return "requirements"
    return None


def render_manifest(kind: str, text: str) -> tuple[str, list[tuple[int, str]]]:
    if kind == "requirements":
        groups = {"dependencies": [_requirement_line(line) for line in _requirement_lines(text)]}
    elif kind == "package.json":
        groups = _package_json(text)
    else:
        groups = _pyproject(text)
    return _join_groups({key: [line for line in lines if line] for key, lines in groups.items()})


def _requirement_lines(text: str):
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].strip()
        if line and not line.startswith(("#", "-", "git+", "http:", "https:")):
            yield line


def _requirement_line(requirement: str, prefix: str = "dependency") -> str | None:
    match = _REQUIREMENT.match(requirement)
    if not match:
        return None
    name, _extras, spec = match.groups()
    return _line(f"{prefix} {_normalize(name)}", spec.replace(" ", "") or "any version")


def _normalize(name: str) -> str:
    """PEP 503 style: ``Django_REST.framework`` and ``django-rest-framework`` are the same."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _package_json(text: str) -> dict[str, list]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise ConfigParseError(f"The JSON file could not be parsed: {error}") from error
    groups: dict[str, list] = {}
    package = groups.setdefault("package", [])
    for key in ("name", "version"):
        if isinstance(data.get(key), str):
            package.append(_line(f"package {key}", data[key]))
    for runtime, spec in (data.get("engines") or {}).items():
        package.append(_line(f"runtime {runtime}", spec))
    for section, prefix in (
        ("dependencies", "dependency"),
        ("devDependencies", "dev dependency"),
        ("peerDependencies", "peer dependency"),
    ):
        entries = data.get(section) or {}
        if isinstance(entries, dict):
            groups[section] = [_line(f"{prefix} {name.lower()}", spec) for name, spec in entries.items()]
    return groups


def _pyproject(text: str) -> dict[str, list]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigParseError(f"The TOML file could not be parsed: {error}") from error
    groups: dict[str, list] = {}
    project = data.get("project") or {}
    poetry = (data.get("tool") or {}).get("poetry") or {}
    package = groups.setdefault("package", [])
    for key in ("name", "version"):
        value = project.get(key) or poetry.get(key)
        if isinstance(value, str):
            package.append(_line(f"package {key}", value))
    if isinstance(project.get("requires-python"), str):
        package.append(_line("runtime python", project["requires-python"]))
    groups["dependencies"] = [_requirement_line(r) for r in project.get("dependencies") or []]
    for extra, requirements in (project.get("optional-dependencies") or {}).items():
        groups[f"optional {extra}"] = [_requirement_line(r, f"optional dependency") for r in requirements]
    for name, spec in (poetry.get("dependencies") or {}).items():
        version = spec.get("version") if isinstance(spec, dict) else spec
        if not isinstance(version, str):
            continue
        if name.lower() == "python":
            package.append(_line("runtime python", version))
        else:
            groups["dependencies"].append(_line(f"dependency {_normalize(name)}", version))
    return groups
