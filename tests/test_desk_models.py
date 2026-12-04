"""The Project Desk ORM classes agree with migrations 009 and 010, column for column."""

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
        _run_migration(engine, _migration_module("010").upgrade)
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
        _run_migration(engine, _migration_module("010").upgrade)
        insp = inspect(engine)
        from src.models import Base
        for name in sorted(DESK_TABLES):
            migrated = {c["name"]: c for c in insp.get_columns(name)}
            for col in Base.metadata.tables[name].c:
                if col.default is not None and not col.nullable and not col.primary_key:
                    assert migrated[col.name]["default"] is not None, f"{name}.{col.name}"
    finally:
        engine.dispose()


def test_010_adds_two_columns_and_three_indexes_and_takes_only_those_back():
    engine = create_engine("sqlite://")
    try:
        _run_migration(engine, _migration_module("009").upgrade)
        before_orders = {c["name"] for c in inspect(engine).get_columns("desk_work_orders")}
        before_items = {c["name"] for c in inspect(engine).get_columns("desk_items")}
        before_indexes = {i["name"] for i in inspect(engine).get_indexes("desk_work_orders")}

        _run_migration(engine, _migration_module("010").upgrade)
        insp = inspect(engine)
        orders = {c["name"]: c for c in insp.get_columns("desk_work_orders")}
        items = {c["name"]: c for c in insp.get_columns("desk_items")}
        assert set(orders) - before_orders == {"model"} and orders["model"]["nullable"]
        assert orders["model"]["type"].length == 64
        assert set(items) - before_items == {"spend_ok_usd"} and items["spend_ok_usd"]["nullable"]
        indexes = {i["name"]: i["column_names"] for i in insp.get_indexes("desk_work_orders")}
        assert set(indexes) - before_indexes == {
            "ix_desk_work_orders_job_id", "ix_desk_work_orders_eval_job_id",
            "ix_desk_work_orders_desk_status"}
        assert indexes["ix_desk_work_orders_desk_status"] == ["desk_id", "status"]

        _run_migration(engine, _migration_module("010").downgrade)
        insp = inspect(engine)
        assert {c["name"] for c in insp.get_columns("desk_work_orders")} == before_orders
        assert {c["name"] for c in insp.get_columns("desk_items")} == before_items
        assert {i["name"] for i in insp.get_indexes("desk_work_orders")} == before_indexes
    finally:
        engine.dispose()


def test_010_source_is_additive():
    import inspect as pyinspect
    source = pyinspect.getsource(_migration_module("010").upgrade)
    for forbidden in ("drop_", "alter_column", "execute(", "rename"):
        assert forbidden not in source
