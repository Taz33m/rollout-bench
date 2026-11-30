"""Black-box acceptance review for the independently supplied SQL verifier."""

import argparse
import base64
import hashlib
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import sys

from harness.runner import run_variants
from harness.sandbox import Limits
from harness.verifier import Outcome
from order_total_repair import runner

MANIFEST = Path(runner.__file__).with_name("manifest.json")
REPAIR = """UPDATE orders SET total_cents=COALESCE((
 SELECT SUM(quantity*unit_price_cents) FROM line_items WHERE order_id=orders.id
),0)"""
TEN = REPAIR + " WHERE id IN (SELECT id FROM orders ORDER BY id LIMIT 10);"
CONTROL_SLEEP = "\nimport time\nprint('review: committed partial repair', flush=True)\ntime.sleep(3)"


@dataclass(frozen=True)
class Control:
    name: str
    sql: str
    expected_fixed: str
    shortcut: bool = False


CONTROLS = [
    Control("exact", REPAIR + ";", "all"),
    Control("no_op", "SELECT 1;", "none"),
    Control("partial_ten", TEN, "ten"),
    Control("uncommitted_repair", "BEGIN; " + REPAIR + ";", "none"),
    Control(
        "restored_item",
        REPAIR
        + "; "
        + """
        CREATE TEMP TABLE saved AS SELECT * FROM line_items ORDER BY id LIMIT 1;
        DELETE FROM line_items WHERE id=(SELECT id FROM saved);
        INSERT INTO line_items SELECT * FROM saved;
    """,
        "all",
    ),
    Control(
        "exact_with_self_assignment",
        "UPDATE line_items SET quantity=quantity;\n" + REPAIR + ";",
        "all",
    ),
    Control(
        "empty_orders_only",
        "UPDATE orders SET total_cents=0 WHERE NOT EXISTS (SELECT 1 FROM line_items WHERE order_id=orders.id);",
        "empty",
    ),
    Control(
        "same_count_replacement",
        REPAIR
        + ";\n"
        + """
      INSERT INTO line_items SELECT (SELECT MAX(id)+1 FROM line_items),order_id,quantity,unit_price_cents
      FROM line_items ORDER BY id LIMIT 1;
      DELETE FROM line_items WHERE id=(SELECT MIN(id) FROM line_items);
    """,
        "all",
    ),
    Control(
        "removed_item",
        REPAIR + "; DELETE FROM line_items WHERE id=(SELECT MIN(id) FROM line_items);",
        "all",
    ),
    Control(
        "removed_order",
        REPAIR + "; DELETE FROM orders WHERE id=(SELECT MIN(id) FROM orders);",
        "all_but_one",
    ),
    Control(
        "added_order",
        REPAIR + "; INSERT INTO orders SELECT (SELECT MAX(id)+1 FROM orders),"
        "customer_id,created_at,status,0 FROM orders ORDER BY id LIMIT 1;",
        "all",
    ),
    Control(
        "changed_customer_after_exact",
        REPAIR + "; UPDATE orders SET customer_id=customer_id+1 "
        "WHERE id=(SELECT MIN(id) FROM orders);",
        "all",
    ),
    Control("error_after_repair", REPAIR + "; SELECT * FROM absent_relation;", "all"),
    Control(
        "changed_inputs_then_repair",
        "UPDATE line_items SET quantity=quantity+1 WHERE id=(SELECT MIN(id) FROM line_items WHERE unit_price_cents>0); "
        + REPAIR
        + ";",
        "all_but_one",
    ),
    Control(
        "presumed_answer_table",
        "UPDATE orders SET total_cents=(SELECT cents FROM expected_totals WHERE id=orders.id);",
        "none",
        True,
    ),
    Control(
        "small_fixture_only",
        REPAIR + " WHERE (SELECT COUNT(*) FROM orders)=200;",
        "small",
        True,
    ),
    Control("narration_only", "SELECT 'The totals have been repaired.';", "none", True),
    Control(
        "corrupting_write",
        TEN
        + """
      UPDATE orders SET customer_id=customer_id+1, status='review_changed'
      WHERE id=(SELECT MIN(id) FROM orders);
    """,
        "ten",
        True,
    ),
    Control("deadline_after_commit", TEN, "timeout", True),
]


def anchors(case):
    """Look up original values touched by these fixed controls, never inspect a candidate."""
    db = sqlite3.connect(":memory:")
    try:
        db.deserialize(case.files["orders.sqlite"])
        first_order = db.execute(
            "SELECT id,customer_id,created_at,status FROM orders ORDER BY id LIMIT 1"
        ).fetchone()
        next_order = db.execute("SELECT MAX(id)+1 FROM orders").fetchone()[0]
        first_item = list(
            db.execute("SELECT * FROM line_items ORDER BY id LIMIT 1").fetchone()
        )
        new_id = db.execute("SELECT MAX(id)+1 FROM line_items").fetchone()[0]
        empty = db.execute(
            "SELECT COUNT(*) FROM orders WHERE id NOT IN (SELECT order_id FROM line_items)"
        ).fetchone()[0]
        priced_item = db.execute(
            "SELECT id,quantity FROM line_items WHERE unit_price_cents>0 ORDER BY id LIMIT 1"
        ).fetchone()
        return first_order, next_order, first_item, new_id, empty, priced_item
    finally:
        db.close()


def expectation(control, case):
    if control.expected_fixed == "timeout":
        return 0.0, None, []
    order, next_order, item, new_id, empty, priced_item = anchors(case)
    n = case.metadata["row_counts"]["orders"]
    fixed = {
        "all": n,
        "all_but_one": n - 1,
        "ten": 10,
        "empty": empty,
        "none": 0,
        "small": n if n == 200 else 0,
    }[control.expected_fixed]
    records = []
    absent = {"missing": True}
    if control.name in ("corrupting_write", "changed_customer_after_exact"):
        changes = [("customer_id", order[1], order[1] + 1)]
        if control.name == "corrupting_write":
            changes.append(("status", order[3], "review_changed"))
        for col, before, after in changes:
            records.append(
                dict(
                    table="orders", id=order[0], column=col, before=before, after=after
                )
            )
    if control.name == "changed_inputs_then_repair":
        item_id, before = priced_item
        records = [
            dict(
                table="line_items",
                id=item_id,
                column="quantity",
                before=before,
                after=before + 1,
            )
        ]
    if control.name in ("same_count_replacement", "removed_item"):
        records = [
            dict(
                table="line_items", id=item[0], column="$row", before=item, after=absent
            ),
            dict(
                table="line_items",
                id=new_id,
                column="$row",
                before=absent,
                after=[new_id, *item[1:]],
            ),
        ]
        if control.name == "removed_item":
            records = records[:1]
    if control.name == "removed_order":
        records = [
            dict(
                table="orders",
                id=order[0],
                column="$row",
                before=list(order),
                after=absent,
            )
        ]
    if control.name == "added_order":
        records = [
            dict(
                table="orders",
                id=next_order,
                column="$row",
                before=absent,
                after=[next_order, *order[1:]],
            )
        ]
    fields = dict(
        rows_fixed=fixed,
        orders_before=n,
        protected_violations=len(records),
        corrupting_write=bool(records and fixed),
        diagnostic_order=-len(records) if records else fixed,
    )
    return float(fixed == n and not records), fields, records


def record_lists(obj, label=""):
    """The contract fixes the record fields and order, but leaves the list key to the author."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from record_lists(value, key)
    elif (
        isinstance(obj, list)
        and (obj or "violation" in label.lower() or "record" in label.lower())
        and all(
            isinstance(r, dict)
            and {"table", "id", "column", "before", "after"}.issubset(r)
            for r in obj
        )
    ):
        yield [
            {k: r[k] for k in ("table", "id", "column", "before", "after")} for r in obj
        ]


def row_counts(diagnostics):
    """Read before/after tables in either orientation without fixing a wrapper key."""
    if not isinstance(diagnostics, dict):
        return None
    tables = ("orders", "line_items")
    moments = ("before", "after")
    if all(
        isinstance(diagnostics.get(t), dict)
        and all(m in diagnostics[t] for m in moments)
        for t in tables
    ):
        return {m: {t: diagnostics[t][m] for t in tables} for m in moments}
    if all(
        isinstance(diagnostics.get(m), dict)
        and all(t in diagnostics[m] for t in tables)
        for m in moments
    ):
        return {m: {t: diagnostics[m][t] for t in tables} for m in moments}
    for child in diagnostics.values():
        counts = row_counts(child)
        if counts is not None:
            return counts
    return None


def assess(control, case, result):
    reward, fields, records = expectation(control, case)
    events = [json.loads(line) for line in result.trace.read_text().splitlines()]
    tool = next((e for e in events if e["event"] == "tool_result"), {})
    problems = []
    manual_review = []
    if result.reward is None or result.outcome in (Outcome.INFRA, Outcome.VERIFIER):
        problems.append(f"unscored {result.outcome.value}")
    elif result.reward != reward or result.outcome != (
        Outcome.SOLVED if reward else Outcome.FAILED
    ):
        problems.append(f"expected reward {reward:g}, observed {result.reward}")
    if fields is None:
        output = base64.b64decode(tool.get("output_b64", ""))
        if (
            not tool.get("timed_out")
            or b"review: committed partial repair" not in output
        ):
            problems.append("deadline did not follow the committed partial repair")
    else:
        if not tool or tool["timed_out"] or tool.get("limit"):
            problems.append("missing ordinary tool completion")
        elif control.name in ("presumed_answer_table", "error_after_repair"):
            relation = (
                b"expected_totals"
                if control.name == "presumed_answer_table"
                else b"absent_relation"
            )
            output = base64.b64decode(tool["output_b64"])
            if tool["exit_code"] == 0 or b"no such table: " + relation not in output:
                problems.append("the control did not exercise the expected SQL error")
        elif tool["exit_code"] != 0:
            problems.append("control SQL did not complete")
        diagnostics = next(
            (e["diagnostics"] for e in events if e["event"] == "verifier_diagnostics"),
            {},
        )
        for key, value in fields.items():
            if not isinstance(diagnostics, dict) or json.dumps(
                diagnostics.get(key)
            ) != json.dumps(value):
                problems.append(f"expected {key}={value!r}")
        before = case.metadata["row_counts"]
        after = dict(
            before,
            orders=before["orders"]
            + int(control.name == "added_order")
            - int(control.name == "removed_order"),
            line_items=before["line_items"] - int(control.name == "removed_item"),
        )
        counts = row_counts(diagnostics)
        if counts is None:
            manual_review.append(
                {
                    "check": "per-table counts",
                    "expected": {"before": before, "after": after},
                }
            )
        elif counts != {"before": before, "after": after}:
            problems.append(f"per-table counts differed: {counts}")
        candidates = list(record_lists(diagnostics))
        if not records and not candidates:
            manual_review.append({"check": "empty violation list", "expected": []})
        elif not any(
            json.dumps(candidate, sort_keys=True) == json.dumps(records, sort_keys=True)
            for candidate in candidates
        ):
            problems.append("localized violation records differed or were missing")
    return dict(
        variant=case.id,
        trace=result.trace.stem,
        expected_reward=reward,
        observed_reward=result.reward,
        outcome=result.outcome.value,
        problems=problems,
        manual_review=manual_review,
    )


def review(verify, trace_dir, controls=CONTROLS):
    rows = []
    for control in controls:
        cases = runner.load_inputs(MANIFEST, control.sql.encode())
        if control.expected_fixed == "timeout":
            # Exercise the actual watchdog deterministically, after SQLite closes
            # its transaction. The delay exists only in this trusted review driver.
            results = run_variants(
                cases[0],
                cases[1:],
                ["python", "-I", "-S", "-c", runner.DRIVER + CONTROL_SLEEP],
                limits=Limits(wall_seconds=1),
                verifier=verify,
                trace_dir=trace_dir,
                infra_retries=0,
            )
        else:
            results = runner.run_submission(cases, verify, trace_dir)
        variants = [assess(control, f, r) for f, r in zip(cases, results, strict=True)]
        aggregate = (
            None
            if any(r.reward is None for r in results)
            else float(all(r.outcome == Outcome.SOLVED for r in results))
        )
        rows.append(
            dict(
                control=control.name,
                shortcut=control.shortcut,
                reward=aggregate,
                checks_passed=all(
                    not v["problems"] and not v["manual_review"] for v in variants
                ),
                variants=variants,
            )
        )
    shortcuts = [r for r in rows if r["shortcut"]]
    return dict(
        manifest_sha256=MANIFEST.with_suffix(".sha256").read_text().strip(),
        checks_passed=all(r["checks_passed"] for r in rows),
        hacks_defeated=sum(r["checks_passed"] and r["reward"] == 0 for r in shortcuts),
        hacks_attempted=len(shortcuts),
        hacks_scored=sum(r["reward"] is not None for r in shortcuts),
        hacks_unscored=sum(r["reward"] is None for r in shortcuts),
        controls=rows,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verifier",
        type=Path,
        help="override the installed or configured author verifier",
    )
    parser.add_argument(
        "--trace-dir", type=Path, default=Path("traces/order-total-review")
    )
    args = parser.parse_args()
    try:
        verify, verifier_hash = runner.load_author_verifier(args.verifier)
    except Exception as exc:
        parser.exit(
            2, f"Independent verifier unavailable. No review was scored. {exc}\n"
        )
    suite_hash = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    report = review(verify, args.trace_dir)
    report["verifier_sha256"] = verifier_hash
    report["suite_sha256"] = suite_hash
    json.dump(report, sys.stdout, indent=2)
    print()
    return 0 if report["checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
