from pathlib import Path

import pytest

from config import config


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def vcr_cassette_dir() -> str:
    return str(Path(__file__).resolve().parent / "fixtures" / "graph")


@pytest.fixture
def vcr_config() -> dict[str, object]:
    return {
        "record_mode": "none",
        "filter_headers": ["authorization", "cookie", "proxy-authorization"],
        "filter_query_parameters": ["api_key", "access_token"],
        "ignore_hosts": ["test"],
        "match_on": [
            "method",
            "scheme",
            "host",
            "port",
            "path",
            "query",
            "body",
        ],
        "allow_playback_repeats": False,
    }


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Prevent tests from reaching live services while permitting local Postgres."""
    allowed_hosts = {config.postgres.host, "127.0.0.1", "::1", "localhost"}
    for item in items:
        item.add_marker(pytest.mark.block_network(allowed_hosts=sorted(allowed_hosts)))
