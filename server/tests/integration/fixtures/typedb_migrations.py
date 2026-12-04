from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest
from typedb.driver import (
    Credentials,
    DriverOptions,
    DriverTlsConfig,
    TypeDB,
)

from config import config
from infrastructure.shared.typedb.client import TypeDbClient


@pytest.fixture
def migration_database(
    monkeypatch: pytest.MonkeyPatch, _verify_test_database: None
) -> Iterator[TypeDbClient]:
    settings = config.typedb
    database_name = f"han_migrations_{uuid4().hex}_test"
    monkeypatch.setattr(settings, "database", database_name)
    tls = (
        DriverTlsConfig.enabled_with_native_root_ca()
        if settings.tls_enabled
        else DriverTlsConfig.disabled()
    )
    driver = TypeDB.driver(
        f"{settings.host}:{settings.port_rpc}",
        Credentials(settings.username, settings.password),
        DriverOptions(tls),
    )
    try:
        with closing(TypeDbClient()) as typedb_client:
            yield typedb_client
    finally:
        if driver.databases.contains(database_name):
            driver.databases.get(database_name).delete()  # pyright: ignore[reportUnknownMemberType]
        driver.close()


@pytest.fixture
def migrations_dir(tmp_path: Path) -> Path:
    _ = (tmp_path / "002.tql").write_text(
        "define attribute probe_score, value integer; probe_entity owns probe_score;",
        encoding="utf-8",
    )
    _ = (tmp_path / "002.down.tql").write_text(
        "undefine owns probe_score from probe_entity; probe_score;", encoding="utf-8"
    )
    _ = (tmp_path / "001.tql").write_text(
        "define attribute probe_label, value string; entity probe_entity, owns probe_label @key;",
        encoding="utf-8",
    )
    _ = (tmp_path / "001.down.tql").write_text(
        "undefine probe_entity; probe_label;", encoding="utf-8"
    )
    _ = (tmp_path / "README.md").write_text(
        "Migration documentation.", encoding="utf-8"
    )
    return tmp_path
