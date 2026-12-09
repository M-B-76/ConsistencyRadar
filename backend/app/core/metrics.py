"""Prometheus metrics in the text exposition format, without extra dependencies.

Request counters are kept in process memory; project, finding, and run counts
are read from the database at scrape time. Labels never contain document
content or project names.
"""

from __future__ import annotations

from collections import defaultdict
import threading

_lock = threading.Lock()
_requests: dict[tuple[str, str], int] = defaultdict(int)
_duration_sum: dict[str, float] = defaultdict(float)


def record_request(method: str, status: int, seconds: float) -> None:
    status_class = f"{status // 100}xx"
    with _lock:
        _requests[(method, status_class)] += 1
        _duration_sum[method] += seconds


def render(database_counts: dict[str, dict[tuple, int]]) -> str:
    """``database_counts`` maps a metric name to {label values: count}."""
    lines = [
        "# HELP radar_http_requests_total HTTP requests by method and status class.",
        "# TYPE radar_http_requests_total counter",
    ]
    with _lock:
        requests = dict(_requests)
        durations = dict(_duration_sum)
    for (method, status_class), count in sorted(requests.items()):
        lines.append(f'radar_http_requests_total{{method="{method}",status="{status_class}"}} {count}')
    lines += [
        "# HELP radar_http_request_duration_seconds_sum Total time spent answering requests.",
        "# TYPE radar_http_request_duration_seconds_sum counter",
    ]
    for method, total in sorted(durations.items()):
        lines.append(f'radar_http_request_duration_seconds_sum{{method="{method}"}} {total:.6f}')

    descriptions = {
        "radar_projects": ("Projects.", ()),
        "radar_documents": ("Current document versions.", ()),
        "radar_findings": ("Findings by status and severity.", ("status", "severity")),
        "radar_analysis_runs": ("Analysis runs by status and provider.", ("status", "provider")),
        "radar_unsupported_claims": ("Evidence checks by verdict.", ("verdict",)),
    }
    for name, (help_text, label_names) in descriptions.items():
        lines += [f"# HELP {name} {help_text}", f"# TYPE {name} gauge"]
        for labels, count in sorted(database_counts.get(name, {}).items()):
            if label_names:
                rendered = ",".join(f'{key}="{_escape(value)}"' for key, value in zip(label_names, labels))
                lines.append(f"{name}{{{rendered}}} {count}")
            else:
                lines.append(f"{name} {count}")
    return "\n".join(lines) + "\n"


def _escape(value) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
