"""The Project Desk ORM classes agree with migration 009, column for column."""

from __future__ import annotations

from sqlalchemy import create_engine, inspect

from tests.test_migrations import DESK_TABLES, _migration_module, _run_migration


def test_models_declare_exactly_the_eight_desk_tables():
    from src.models import Base
    declared = {n for n in Base.metadata.tables if n.startswith("desk_")}
    assert declared == DESK_TABLES


def test_models_match_migration_tables():
    from src.models import Base
    engine = create_engine("sqlite://")
    try:
        _run_migration(engine, _migration_module("009").upgrade)
        insp = inspect(engine)
        for name in sorted(DESK_TABLES):
            migrated = {c["name"]: c for c in insp.get_columns(name)}
            orm = Base.metadata.tables[name].c
            assert set(migrated) == set(orm.keys()), name
            for col in orm:
                assert migrated[col.name]["nullable"] == col.nullable, f"{name}.{col.name}"
                orm_len = getattr(col.type, "length", None)
                if orm_len is not None:
                    assert migrated[col.name]["type"].length == orm_len, f"{name}.{col.name}"
    finally:
        engine.dispose()


def test_every_non_null_default_has_a_server_default():
    """Rows inserted by raw SQL (or a future backfill) must not depend on the ORM."""
    engine = create_engine("sqlite://")
    try:
        _run_migration(engine, _migration_module("009").upgrade)
        insp = inspect(engine)
        from src.models import Base
        for name in sorted(DESK_TABLES):
            migrated = {c["name"]: c for c in insp.get_columns(name)}
            for col in Base.metadata.tables[name].c:
                if col.default is not None and not col.nullable and not col.primary_key:
                    assert migrated[col.name]["default"] is not None, f"{name}.{col.name}"
    finally:
        engine.dispose()
