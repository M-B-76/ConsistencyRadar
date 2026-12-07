"""Turn configuration files and OpenAPI specifications into checkable lines.

Configuration (JSON, YAML, TOML, .env, INI) is flattened into one
``key.path = value`` line per setting, which the claim extractor reads as a
configuration claim: ``auth.password.min_length = 8`` can then violate the
rule "Passwords must be at least 12 characters" or contradict a README.

OpenAPI documents are summarised per operation instead ("POST /users
required fields = email, username"), the form documentation is compared with.

Values of secret-looking keys (passwords, tokens, API keys) and credentials
embedded in URLs are redacted from the extracted text.
"""

from __future__ import annotations

import configparser
import json
import re
import tomllib

import yaml

MAX_LINES = 5000
MAX_VALUE_LENGTH = 300
_METHODS = ("get", "put", "post", "delete", "patch", "head", "options")
_SECRET_KEY = re.compile(
    r"pass(word|wd)?|secret|token|api[_-]?key|private[_-]?key|access[_-]?key|credential|"
    r"auth[_-]?key|client[_-]?secret|connection[_-]?string|\bdsn\b|signing[_-]?key",
    re.IGNORECASE,
)
_URL_CREDENTIALS = re.compile(r"(://)[^/@\s:]+:[^/@\s]+@")
REDACTED = "[redacted]"


class ConfigParseError(ValueError):
    pass


def load_config(kind: str, text: str):
    """Parse configuration text of ``kind`` (json, yaml, toml, env, ini) into Python data."""
    try:
        if kind == "json":
            return json.loads(text)
        if kind == "yaml":
            documents = [doc for doc in yaml.safe_load_all(text) if doc is not None]
            return documents[0] if len(documents) == 1 else documents
        if kind == "toml":
            return tomllib.loads(text)
        if kind == "env":
            return _parse_env(text)
        if kind == "ini":
            parser = configparser.ConfigParser(interpolation=None)
            parser.optionxform = str  # keep key case
            parser.read_string(text)
            data = {section: dict(parser[section]) for section in parser.sections()}
            if parser.defaults():
                data["DEFAULT"] = dict(parser.defaults())
            return data
    except (json.JSONDecodeError, yaml.YAMLError, tomllib.TOMLDecodeError, configparser.Error) as error:
        raise ConfigParseError(f"The {kind.upper()} file could not be parsed: {error}") from error
    raise ConfigParseError(f"Unsupported configuration type '{kind}'.")


def is_openapi(data) -> bool:
    return isinstance(data, dict) and ("openapi" in data or "swagger" in data) and "paths" in data


def render_config(data) -> tuple[str, list[tuple[int, str]]]:
    """Flatten configuration data into ``key = value`` lines, grouped by top-level key.

    Returns the text and (offset, heading) sections, one per top-level key.
    """
    groups: dict[str, list[str]] = {}
    count = 0
    for path, value in _leaves(data, ""):
        if count >= MAX_LINES:
            break
        line = _line(path, value)
        if line:
            groups.setdefault(path.split(".")[0], []).append(line)
            count += 1
    return _join_groups(groups)


def render_openapi(spec: dict) -> tuple[str, list[tuple[int, str]]]:
    groups: dict[str, list[str]] = {}
    info = spec.get("info") or {}
    general = groups.setdefault("API", [])
    for key in ("title", "version"):
        if isinstance(info.get(key), (str, int, float)):
            general.append(_line(f"api {key}", info[key]))
    for server in spec.get("servers") or []:
        if isinstance(server, dict) and server.get("url"):
            general.append(_line("api server url", server["url"]))
    schemes = (spec.get("components") or {}).get("securitySchemes") or {}
    for name, scheme in schemes.items():
        if isinstance(scheme, dict):
            description = " ".join(
                str(scheme[k]) for k in ("type", "scheme", "bearerFormat", "in") if scheme.get(k)
            )
            general.append(_line(f"security scheme {name}", description or name))
    if spec.get("security"):
        general.append(_line("api authentication", _security_names(spec["security"])))

    for path, operations in (spec.get("paths") or {}).items():
        if not isinstance(operations, dict):
            continue
        for method in _METHODS:
            operation = operations.get(method)
            if not isinstance(operation, dict):
                continue
            label = f"{method.upper()} {path}"
            lines = groups.setdefault(label, [])
            schema, shared = _request_schema(spec, operation)
            if schema:
                properties = list((schema.get("properties") or {}).keys())
                if schema.get("required"):
                    lines.append(_line(f"{label} required fields", ", ".join(map(str, schema["required"]))))
                if properties:
                    lines.append(_line(f"{label} accepted fields", ", ".join(map(str, properties))))
                if not shared:  # a referenced schema lists its constraints once, below
                    for name, prop in (schema.get("properties") or {}).items():
                        lines.extend(_constraint_lines(f"{label} field {name}", _resolve(spec, prop)))
            required_parameters = [
                p.get("name") for p in operation.get("parameters") or []
                if isinstance(p, dict) and p.get("required") and p.get("name")
            ]
            if required_parameters:
                lines.append(_line(f"{label} required parameters", ", ".join(required_parameters)))
            if operation.get("responses"):
                lines.append(_line(f"{label} responses", ", ".join(map(str, operation["responses"].keys()))))
            if "security" in operation:
                lines.append(_line(f"{label} authentication", _security_names(operation["security"]) or "none"))
            if operation.get("deprecated"):
                lines.append(_line(f"{label} deprecated", "true"))

    for name, schema in ((spec.get("components") or {}).get("schemas") or {}).items():
        if isinstance(schema, dict):
            lines = groups.setdefault(f"schema {name}", [])
            if schema.get("required"):
                lines.append(_line(f"schema {name} required fields", ", ".join(map(str, schema["required"]))))
            for prop_name, prop in (schema.get("properties") or {}).items():
                lines.extend(_constraint_lines(f"schema {name} field {prop_name}", _resolve(spec, prop)))
    return _join_groups({key: [line for line in lines if line] for key, lines in groups.items()})


def _parse_env(text: str) -> dict:
    data = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, separator, value = line.partition("=")
        if not separator or not key.strip():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        data[key.strip()] = value
    return data


def _leaves(node, path: str):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _leaves(value, f"{path}.{key}" if path else str(key))
    elif isinstance(node, list):
        if all(not isinstance(item, (dict, list)) for item in node) and len(node) <= 20:
            yield path, ", ".join("null" if item is None else str(item) for item in node)
        else:
            for index, item in enumerate(node):
                yield from _leaves(item, f"{path}.{index}" if path else str(index))
    else:
        yield path, node


def _line(key: str, value) -> str | None:
    if value is None:
        value = "null"
    elif isinstance(value, bool):
        value = "true" if value else "false"
    value = str(value).replace("\n", " ").strip()
    if not key or not value or len(value) > MAX_VALUE_LENGTH:
        return None
    if _SECRET_KEY.search(key) and not re.fullmatch(r"-?\d+(\.\d+)?|true|false|null", value):
        value = REDACTED
    value = _URL_CREDENTIALS.sub(r"\1" + REDACTED + "@", value)
    return f"{key} = {value}"


def _join_groups(groups: dict[str, list[str]]) -> tuple[str, list[tuple[int, str]]]:
    parts, sections, offset = [], [], 0
    for heading, lines in groups.items():
        lines = [line for line in lines if line]
        if not lines:
            continue
        if parts:
            parts.append("\n\n")
            offset += 2
        block = "\n".join(lines)
        sections.append((offset, heading))
        parts.append(block)
        offset += len(block)
    return "".join(parts), sections


def _resolve(spec: dict, node, depth: int = 0):
    """Follow a local ``$ref`` (one level deep is enough for summaries)."""
    if isinstance(node, dict) and isinstance(node.get("$ref"), str) and depth < 5:
        ref = node["$ref"]
        if ref.startswith("#/"):
            target = spec
            for part in ref[2:].split("/"):
                target = target.get(part, {}) if isinstance(target, dict) else {}
            return _resolve(spec, target, depth + 1)
    return node if isinstance(node, dict) else {}


def _request_schema(spec: dict, operation: dict) -> tuple[dict, bool]:
    """The request body schema, and whether it is a shared (``$ref``) component."""
    body = _resolve(spec, operation.get("requestBody") or {})
    content = body.get("content") or {}
    media = (content.get("application/json") or next(iter(content.values()), {})) if content else {}
    raw = (media or {}).get("schema") or {}
    if not raw and operation.get("parameters"):  # Swagger 2 body parameter
        for parameter in operation["parameters"]:
            if isinstance(parameter, dict) and parameter.get("in") == "body":
                raw = parameter.get("schema") or {}
    return _resolve(spec, raw), isinstance(raw, dict) and "$ref" in raw


_CONSTRAINTS = {
    "minLength": "min length", "maxLength": "max length", "minimum": "minimum",
    "maximum": "maximum", "minItems": "min items", "maxItems": "max items",
    "pattern": "pattern", "format": "format", "default": "default",
}


def _constraint_lines(prefix: str, schema: dict) -> list[str]:
    lines = []
    for key, label in _CONSTRAINTS.items():
        if key in schema and not isinstance(schema[key], (dict, list)):
            lines.append(_line(f"{prefix} {label}", schema[key]))
    if isinstance(schema.get("enum"), list):
        lines.append(_line(f"{prefix} allowed values", ", ".join(map(str, schema["enum"]))))
    return [line for line in lines if line]


def _security_names(requirements) -> str:
    names = []
    for requirement in requirements or []:
        if isinstance(requirement, dict):
            names.extend(requirement.keys())
    return ", ".join(dict.fromkeys(names))
