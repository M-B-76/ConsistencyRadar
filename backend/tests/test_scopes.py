from types import SimpleNamespace

from app.services.analysis.comparator import different_scopes, environments


def _claim(text: str):
    return SimpleNamespace(text=text)


def test_environment_detection() -> None:
    assert environments("The production API rate limit is 100 requests per minute.") == {"production"}
    assert environments("The staging API rate limit is 1000 requests per minute so that load tests can run.") == {"staging"}
    assert environments("Load tests ran for two hours.") == frozenset()


def test_pairs_about_different_environments_are_skipped() -> None:
    production = _claim("The production API rate limit is 100 requests per minute per client.")
    staging = _claim("The staging API rate limit is 1000 requests per minute per client.")
    unscoped = _claim("The API rate limit is 500 requests per minute per client.")

    assert different_scopes(production, staging)
    assert not different_scopes(production, unscoped)
    assert not different_scopes(production, _claim("Production limits are 200 requests per minute."))
