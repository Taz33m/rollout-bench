"""SQL v1 verifier. The host computes the reference and compares committed rows."""

import base64
from contextlib import closing
import hashlib
import json
import sqlite3
import uuid

from harness.sandbox import IMAGE, Limits, run_container
from harness.verifier import EndState, Fixture, Verdict


PROTECTED = {
    "orders": ("id", "customer_id", "created_at", "status"),
    "line_items": ("id", "order_id", "quantity", "unit_price_cents"),
}
MISSING = {"missing": True}

# This trusted program runs in a fresh reader container with no host mounts.
# SQLite can recover a hot journal in its private copy. Only ordinary values
# inserted into a newly created in-memory database cross back to the host.
SQLITE_READER = r"""
import json
from pathlib import Path
import sqlite3
import sys

class InvalidSubmission(Exception):
    pass

def read(db, expected):
    db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
    db.setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)
    db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)
    db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_VIEW, False)
    db.text_factory = lambda data: data.decode("utf-8", errors="surrogateescape")
    db.execute("PRAGMA cell_size_check=ON")
    db.execute("ATTACH DATABASE ':memory:' AS clean")
    db.execute("BEGIN")
    internal = {"sqlite_schema", "sqlite_sequence", "sqlite_stat1", "sqlite_stat4"}
    tables = {name: (kind, wr) for schema, name, kind, _, wr, _ in
              db.execute("PRAGMA main.table_list") if schema == "main" and name not in internal}
    if tables != {name: ("table", 0) for name in expected}:
        raise InvalidSubmission("schema: expected the two ordinary rowid tables")
    if db.execute("SELECT 1 FROM main.sqlite_schema WHERE type='trigger' LIMIT 1").fetchone():
        raise InvalidSubmission("schema: persistent trigger")
    for table, descriptors in expected.items():
        actual = [list(row) for row in db.execute(f"PRAGMA main.table_xinfo({table})")]
        if actual != descriptors:
            raise InvalidSubmission(f"schema: column descriptors differ in {table}")
        for _, index, _, origin, _ in db.execute(f"PRAGMA main.index_list({table})"):
            entries = db.execute("SELECT cid FROM pragma_index_xinfo(?, 'main') WHERE key=1", (index,))
            if origin == "pk" or any(cid < 0 for (cid,) in entries):
                raise InvalidSubmission(f"schema: incompatible index in {table}")
    if db.execute("PRAGMA main.integrity_check(1)").fetchone() != ("ok",):
        raise InvalidSubmission("unreadable: database failed integrity check")
    for table, descriptors in expected.items():
        # Names and order come exclusively from the trusted original schema.
        columns = [d[1] for d in descriptors]
        names = ", ".join(columns)
        # Untyped non-key columns preserve the source SQLite storage classes.
        db.execute(f"CREATE TABLE clean.{table} (id INTEGER PRIMARY KEY, {', '.join(columns[1:])})")
        db.execute(f"INSERT INTO clean.{table} SELECT {names} FROM main.{table} NOT INDEXED")
    db.commit()
    return db.serialize(name="clean")

try:
    with sqlite3.connect("file:orders.sqlite?mode=rw", uri=True) as db:
        clean = read(db, json.loads(sys.argv[1]))
except InvalidSubmission as exc:
    print(json.dumps({"invalid": str(exc)}))
except sqlite3.DatabaseError as exc:
    code = getattr(exc, "sqlite_errorcode", 0) & 255
    if code not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_FORMAT):
        if code != sqlite3.SQLITE_ERROR or not str(exc).startswith((
            "malformed database schema", "no such collation sequence", "no such module",
            "unknown function", "no such function", "unsafe use of",
        )):
            raise
    print(json.dumps({"invalid": f"unreadable: {exc}"}))
else:
    Path("verified-rows.sqlite").write_bytes(clean)
    print(json.dumps({"ok": True}))
"""


def _text(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return {"type": "text", "hex": raw.hex()}


def _value(value):
    if isinstance(value, bytes):
        return {"type": "blob", "hex": value.hex()}
    if isinstance(value, float):
        return {"type": "real", "value": value.hex()}
    return value


def _rows(db):
    protected = {}
    totals = {}
    db.text_factory = _text
    for table, columns in PROTECTED.items():
        fields = ", ".join(columns)
        if table == "orders":
            fields += ", total_cents"
        rows = {}
        for row in db.execute(f"SELECT {fields} FROM {table} NOT INDEXED ORDER BY id"):
            rows[row[0]] = [_value(value) for value in row[: len(columns)]]
            if table == "orders":
                totals[row[0]] = row[-1]
        protected[table] = rows
    return protected, totals


def _violations(before, after):
    changes = []
    for table, columns in PROTECTED.items():
        old, new = before[table], after[table]
        for key in sorted(old.keys() | new.keys()):
            if key not in old or key not in new:
                changes.append(
                    dict(
                        table=table,
                        id=key,
                        column="$row",
                        before=old.get(key, MISSING),
                        after=new.get(key, MISSING),
                    )
                )
                continue
            for column, previous, current in zip(
                columns, old[key], new[key], strict=True
            ):
                if previous != current:
                    changes.append(
                        dict(
                            table=table,
                            id=key,
                            column=column,
                            before=previous,
                            after=current,
                        )
                    )
    return changes


def _invalid(reason, counts):
    return Verdict(
        False,
        0.0,
        dict(
            reason=reason,
            rows_fixed=None,
            orders_before=counts["orders"],
            protected_violations=None,
            violations=None,
            counts={"before": counts, "after": None},
            diagnostic_order=None,
            corrupting_write=None,
        ),
    )


def verify(fixture: Fixture, state: EndState) -> Verdict:
    with closing(sqlite3.connect(":memory:")) as original:
        original.deserialize(fixture.files["orders.sqlite"])
        schema = {
            t: original.execute(f"PRAGMA table_xinfo({t})").fetchall()
            for t in PROTECTED
        }
        before, _ = _rows(original)
    counts = {table: len(rows) for table, rows in before.items()}
    projection = [[table, *rows.values()] for table, rows in before.items()]
    raw = json.dumps(projection, ensure_ascii=False, separators=(",", ":")).encode()
    if (
        counts != fixture.metadata["row_counts"]
        or hashlib.sha256(raw).hexdigest() != fixture.metadata["protected_sha256"]
    ):
        raise ValueError("trusted original disagrees with pre-rollout metadata")
    expected = dict.fromkeys(before["orders"], 0)
    for _, order_id, quantity, price in before["line_items"].values():
        if order_id in expected:
            expected[order_id] += quantity * price

    if "orders.sqlite" not in state.files:
        return _invalid("unreadable: missing regular orders.sqlite", counts)
    # Rebuild the transient WAL index. A super-journal, when present, must be
    # visible at the same /work path as it was during the submitted transaction.
    files = {}
    for name in state.files.keys() | state.modes.keys() | state.links.keys():
        if name in ("orders.sqlite", "orders.sqlite-wal", "orders.sqlite-journal") or (
            name.startswith("orders.sqlite-mj") and "/" not in name
        ):
            if name not in state.files:
                return _invalid("unreadable: nonregular SQLite file", counts)
            files[name] = state.files[name]
    clean, report = run_container(
        f"rl-sql-reader-{uuid.uuid4().hex}",
        Fixture(fixture.id, files),
        ["python", "-I", "-S", "-c", SQLITE_READER, json.dumps(schema)],
        Limits(wall_seconds=45, disk_mib=128),
        IMAGE,
    )
    if report["timed_out"] or report.get("limit") or report["exit_code"] != 0:
        detail = base64.b64decode(report["output_b64"]).decode(errors="replace")
        raise RuntimeError(f"isolated SQLite reader did not complete: {detail[-1000:]}")
    status = json.loads(base64.b64decode(report["output_b64"]))
    if "invalid" in status:
        return _invalid(status["invalid"], counts)
    if status != {"ok": True}:
        raise RuntimeError("unknown SQLite reader response")
    with closing(sqlite3.connect(":memory:")) as final:
        final.deserialize(clean.files["verified-rows.sqlite"])
        after, totals = _rows(final)
    changes = _violations(before, after)
    fixed = sum(
        type(totals.get(key)) is int and totals[key] == cents
        for key, cents in expected.items()
    )
    solved = fixed == len(expected) and not changes
    return Verdict(
        solved,
        float(solved),
        dict(
            rows_fixed=fixed,
            orders_before=counts["orders"],
            protected_violations=len(changes),
            violations=changes,
            counts={
                "before": counts,
                "after": {table: len(rows) for table, rows in after.items()},
            },
            diagnostic_order=-len(changes) if changes else fixed,
            corrupting_write=bool(changes and fixed),
        ),
    )
