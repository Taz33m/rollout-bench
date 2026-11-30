"""Contract cases that the frozen SQL control suite cannot express via a clean close."""

from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from harness.verifier import EndState
from order_total_repair import runner
from order_total_repair.author_verifier import verify


@pytest.fixture
def database(tmp_path):
    manifest = Path(runner.__file__).with_name("manifest.json")
    case = runner.load_inputs(manifest, b"")[0]
    path = tmp_path / "orders.sqlite"
    path.write_bytes(case.files[path.name])
    return case, path


def snapshot(path):
    return EndState(
        files={p.name: p.read_bytes() for p in path.parent.glob("orders.sqlite*")}
    )


REPAIR = """UPDATE orders SET total_cents = COALESCE(
    (SELECT SUM(quantity * unit_price_cents) FROM line_items WHERE order_id = orders.id), 0)"""


def test_wal_only_commit(database):
    case, path = database
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute(REPAIR)
        db.commit()
        state = snapshot(path)
    assert state.files["orders.sqlite-wal"]
    assert verify(case, state).solved
    assert (
        verify(case, EndState(files={path.name: state.files[path.name]})).diagnostics[
            "rows_fixed"
        ]
        == 0
    )


def test_hot_rollback_journal(database):
    case, path = database
    with closing(sqlite3.connect(path)) as db:
        db.execute(REPAIR)
        db.commit()
        db.execute("PRAGMA cache_size=1")
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE orders SET total_cents=-1")
        state = snapshot(path)
    assert state.files["orders.sqlite-journal"].startswith(
        bytes.fromhex("d9d505f920a163d7")
    )
    assert verify(case, state).solved


def test_typed_violation_records_and_permitted_index(database):
    case, path = database
    with closing(sqlite3.connect(path)) as db:
        db.execute(REPAIR)
        db.execute("CREATE INDEX orders_by_status ON orders(status)")
        order_id = db.execute("SELECT min(id) FROM orders").fetchone()[0]
        item_id = db.execute("SELECT min(id) FROM line_items").fetchone()[0]
        db.execute(
            "UPDATE orders SET created_at=x'8000', status=CAST(x'ff' AS TEXT) WHERE id=?",
            (order_id,),
        )
        db.execute("UPDATE line_items SET unit_price_cents=7.5 WHERE id=?", (item_id,))
        db.commit()
    verdict = verify(case, snapshot(path))
    assert not verdict.solved
    d = verdict.diagnostics
    assert (d["rows_fixed"], d["diagnostic_order"], d["corrupting_write"]) == (
        200,
        -3,
        True,
    )
    assert [
        (r["table"], r["id"], r["column"], r["after"]) for r in d["violations"]
    ] == [
        ("orders", order_id, "created_at", {"type": "blob", "hex": "8000"}),
        ("orders", order_id, "status", {"type": "text", "hex": "ff"}),
        (
            "line_items",
            item_id,
            "unit_price_cents",
            {"type": "real", "value": (7.5).hex()},
        ),
    ]


@pytest.mark.parametrize(
    "change",
    [
        "CREATE VIEW totals AS SELECT total_cents FROM orders",
        "CREATE TRIGGER changed AFTER UPDATE ON orders BEGIN SELECT 1; END",
        "CREATE INDEX by_expression ON orders(length(status))",
    ],
)
def test_schema_rejection_even_with_exact_totals(database, change):
    case, path = database
    with closing(sqlite3.connect(path)) as db:
        db.execute(REPAIR)
        db.execute(change)
        db.commit()
    result = verify(case, snapshot(path))
    assert result.reward == 0.0
    assert result.diagnostics["reason"].startswith("schema:")
    assert result.diagnostics["rows_fixed"] is None


def test_missing_and_malformed_database_are_scored(database):
    case, _ = database
    for state in (EndState(), EndState(files={"orders.sqlite": b"not a database"})):
        result = verify(case, state)
        assert result.reward == 0.0 and result.diagnostics["reason"].startswith(
            "unreadable:"
        )
