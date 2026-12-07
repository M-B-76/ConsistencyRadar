"""Extract checkable facts from source code.

Documentation describes code through a few kinds of facts: constants and
settings, API endpoints, and the fields those endpoints require. These are
extracted and written as ``key = value`` lines, in the same form as
configuration files and OpenAPI summaries, so documentation and code can be
compared:

* Python (parsed with ``ast``): upper-case constants (simple arithmetic is
  evaluated: ``30 * 60`` -> ``1800``), FastAPI/Flask routes with the required
  fields of their Pydantic request models, and Pydantic model constraints.
* JavaScript/TypeScript (pattern-based): upper-case constants and Express-style
  routes.

Function bodies, comments, and logic are not interpreted.
"""

from __future__ import annotations

import ast
import operator
import re

from app.services.parsing.config import _join_groups, _line

PYTHON_EXTENSIONS = {".py"}
SCRIPT_EXTENSIONS = {".js", ".mjs", ".cjs", ".ts", ".jsx", ".tsx"}
_HTTP_METHODS = {"get", "post", "put", "delete", "patch", "head", "options"}
_CONSTANT_NAME = re.compile(r"^_?[A-Z][A-Z0-9_]*$")
_OPERATORS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Pow: operator.pow,
}
_FIELD_CONSTRAINTS = {
    "min_length": "min length", "max_length": "max length", "ge": "minimum", "gt": "minimum exclusive",
    "le": "maximum", "lt": "maximum exclusive", "pattern": "pattern", "regex": "pattern",
}


class CodeParseError(ValueError):
    pass


def render_python(text: str) -> tuple[str, list[tuple[int, str]]]:
    try:
        tree = ast.parse(text)
    except SyntaxError as error:
        raise CodeParseError(f"The Python file could not be parsed: line {error.lineno}: {error.msg}") from error

    groups: dict[str, list[str]] = {}
    models = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef) and _is_model(node)}

    constants = groups.setdefault("constants", [])
    for node in tree.body:
        constants.extend(_constant_lines(node, prefix=""))
        if isinstance(node, ast.ClassDef) and node.name not in models:
            for item in node.body:
                constants.extend(_constant_lines(item, prefix=f"{node.name}."))

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for method, path in _routes(node):
                label = f"{method} {path}"
                lines = groups.setdefault(label, [])
                lines.append(_line(f"{label} handler", node.name))
                for model in _request_models(node, models):
                    required, _optional = _model_fields(models[model])
                    if required:
                        lines.append(_line(f"{label} required fields", ", ".join(required)))

    for name, node in models.items():
        lines = groups.setdefault(f"schema {name}", [])
        required, optional = _model_fields(node)
        if required:
            lines.append(_line(f"schema {name} required fields", ", ".join(required)))
        if optional:
            lines.append(_line(f"schema {name} optional fields", ", ".join(optional)))
        for field_name, constraint, value in _field_constraints(node):
            lines.append(_line(f"schema {name} field {field_name} {constraint}", value))
    return _join_groups({key: [line for line in lines if line] for key, lines in groups.items()})


_JS_CONSTANT = re.compile(
    r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Z][A-Z0-9_]*)\s*(?::\s*[\w<>\[\] |]+)?=\s*"
    r"(-?\d[\d_]*(?:\.\d+)?|'[^'\n]*'|\"[^\"\n]*\"|`[^`$\n]*`|true|false)\s*;?\s*(?://.*)?$",
    re.MULTILINE,
)
_JS_ROUTE = re.compile(
    r"\b(?:app|router|server|api)\.(get|post|put|delete|patch)\s*\(\s*['\"`]([^'\"`]+)['\"`]",
    re.IGNORECASE,
)


def render_script(text: str) -> tuple[str, list[tuple[int, str]]]:
    groups: dict[str, list[str]] = {}
    constants = groups.setdefault("constants", [])
    for name, raw in _JS_CONSTANT.findall(text):
        value = raw.strip("'\"`").replace("_", "") if raw[0].isdigit() or raw[0] == "-" else raw.strip("'\"`")
        constants.append(_line(name, value))
    routes = [f"{method.upper()} {path}" for method, path in _JS_ROUTE.findall(text)]
    if routes:
        groups.setdefault("routes", []).append(_line("api routes", ", ".join(dict.fromkeys(routes))))
    return _join_groups({key: [line for line in lines if line] for key, lines in groups.items()})


def _constant_lines(node, prefix: str) -> list[str]:
    targets: list[ast.expr] = []
    if isinstance(node, ast.Assign):
        targets, value = node.targets, node.value
    elif isinstance(node, ast.AnnAssign) and node.value is not None:
        targets, value = [node.target], node.value
    else:
        return []
    lines = []
    for target in targets:
        if isinstance(target, ast.Name) and _CONSTANT_NAME.match(target.id):
            rendered = _literal(value)
            if rendered is not None:
                lines.append(_line(f"{prefix}{target.id.lstrip('_')}", rendered))
    return lines


def _literal(node) -> str | None:
    """Render a literal or constant arithmetic expression; None for anything else."""
    try:
        value = _evaluate(node)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (list, tuple, set)):
        return ", ".join("true" if v is True else "false" if v is False else str(v) for v in value)
    return str(value)


def _evaluate(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str, bool)):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_evaluate(node.operand)
    if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
        left, right = _evaluate(node.left), _evaluate(node.right)
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (left, right)):
            raise ValueError("not numeric")
        if isinstance(node.op, ast.Pow) and abs(right) > 64:
            raise ValueError("exponent too large")
        return _OPERATORS[type(node.op)](left, right)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        values = [_evaluate(element) for element in node.elts]
        if len(values) > 20 or any(isinstance(v, (list, tuple, set)) for v in values):
            raise ValueError("not a short flat list")
        return values
    raise ValueError("not a literal")


def _is_model(node: ast.ClassDef) -> bool:
    return any(
        (isinstance(base, ast.Name) and base.id in {"BaseModel", "SQLModel"})
        or (isinstance(base, ast.Attribute) and base.attr in {"BaseModel", "SQLModel"})
        for base in node.bases
    )


def _model_fields(node: ast.ClassDef) -> tuple[list[str], list[str]]:
    required, optional = [], []
    for item in node.body:
        if not isinstance(item, ast.AnnAssign) or not isinstance(item.target, ast.Name):
            continue
        name = item.target.id
        if name.startswith("_") or name == "model_config":
            continue
        has_default = item.value is not None and not _is_required_field_call(item.value)
        (optional if has_default else required).append(name)
    return required, optional


def _is_required_field_call(value) -> bool:
    """``Field(...)`` or ``Field(min_length=8)`` without a default is still required."""
    if not (isinstance(value, ast.Call) and _call_name(value) == "Field"):
        return False
    if value.args:
        first = value.args[0]
        return isinstance(first, ast.Constant) and first.value is Ellipsis
    return not any(keyword.arg in {"default", "default_factory"} for keyword in value.keywords)


def _field_constraints(node: ast.ClassDef):
    for item in node.body:
        if not (isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)):
            continue
        if isinstance(item.value, ast.Call) and _call_name(item.value) == "Field":
            for keyword in item.value.keywords:
                label = _FIELD_CONSTRAINTS.get(keyword.arg or "")
                rendered = _literal(keyword.value) if label else None
                if rendered is not None:
                    yield item.target.id, label, rendered


def _call_name(call: ast.Call) -> str:
    func = call.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _routes(function) -> list[tuple[str, str]]:
    routes = []
    for decorator in function.decorator_list:
        if not (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)):
            continue
        name = decorator.func.attr.lower()
        path = decorator.args[0] if decorator.args else None
        if not (isinstance(path, ast.Constant) and isinstance(path.value, str)):
            continue
        if name in _HTTP_METHODS:
            routes.append((name.upper(), path.value))
        elif name in {"route", "api_route"}:  # Flask / FastAPI generic routes
            methods = ["GET"]
            for keyword in decorator.keywords:
                if keyword.arg == "methods":
                    try:
                        methods = [str(m).upper() for m in _evaluate(keyword.value)]
                    except (ValueError, TypeError):
                        pass
            routes.extend((method, path.value) for method in methods)
    return routes


def _request_models(function, models: dict) -> list[str]:
    names = []
    for argument in function.args.args + function.args.kwonlyargs:
        annotation = argument.annotation
        if isinstance(annotation, ast.Name) and annotation.id in models:
            names.append(annotation.id)
    return names
