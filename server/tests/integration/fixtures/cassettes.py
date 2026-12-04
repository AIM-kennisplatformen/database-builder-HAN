from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def vcr_cassette_dir() -> str:
    return str(Path(__file__).resolve().with_name("cassettes"))
