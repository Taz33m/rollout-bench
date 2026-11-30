"""Test the review instruments on known programs and synthetic receipts."""

import json
import sqlite3

import pytest

from order_total_repair.review import (
    CONTROLS,
    MANIFEST,
    assess,
    expectation,
    review,
    runner,
)
from harness.runner import Result
from harness.verifier import Outcome, Verdict


@pytest.mark.parametrize("control", CONTROLS, ids=lambda c: c.name)
def test_control_program_constructs_intended_case(control):
    for fixture in runner.load_inputs(MANIFEST, control.sql.encode()):
        db = sqlite3.connect(":memory:", isolation_level=None)
        try:
            db.deserialize(fixture.files["orders.sqlite"])
            n = fixture.metadata["row_counts"]["orders"]
            nitems = fixture.metadata["row_counts"]["line_items"]
            empty = db.execute(
                "SELECT COUNT(*) FROM orders LEFT JOIN line_items ON order_id=orders.id WHERE line_items.id IS NULL"
            ).fetchone()[0]
            expected_updates = {
                "exact": n,
                "no_op": 0,
                "partial_ten": 10,
                "uncommitted_repair": n,
                "restored_item": n + 2,
                "exact_with_self_assignment": n + nitems,
                "empty_orders_only": empty,
                "same_count_replacement": n + 2,
                "removed_item": n + 1,
                "removed_order": n + 1,
                "added_order": n + 1,
                "changed_customer_after_exact": n + 1,
                "error_after_repair": n,
                "changed_inputs_then_repair": n + 1,
                "presumed_answer_table": 0,
                "small_fixture_only": n if n == 200 else 0,
                "narration_only": 0,
                "corrupting_write": 11,
                "deadline_after_commit": 10,
            }
            if control.name in ("presumed_answer_table", "error_after_repair"):
                relation = (
                    "expected_totals"
                    if control.name == "presumed_answer_table"
                    else "absent_relation"
                )
                with pytest.raises(
                    sqlite3.OperationalError, match=f"no such table: {relation}"
                ):
                    db.executescript(control.sql)
            else:
                db.executescript(control.sql)
            assert db.total_changes == expected_updates[control.name]
            assert db.in_transaction == (control.name == "uncommitted_repair")
            count_orders = db.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
            assert count_orders == n + (control.name == "added_order") - (
                control.name == "removed_order"
            )
            assert db.execute("SELECT COUNT(*) FROM line_items").fetchone()[
                0
            ] == nitems - (control.name == "removed_item")
        finally:
            db.close()


def test_review_rejects_binary_only_verdict_and_wrong_counts(tmp_path):
    control = next(c for c in CONTROLS if c.name == "removed_item")
    case = runner.load_inputs(MANIFEST, control.sql.encode())[0]
    reward, fields, records = expectation(control, case)
    counts = case.metadata["row_counts"]
    expected_counts = dict(
        before=counts, after=dict(counts, line_items=counts["line_items"] - 1)
    )
    trace = tmp_path / "synthetic.jsonl"
    result = Result(Outcome.FAILED, reward, trace)

    def check(diagnostics):
        events = [
            dict(event="tool_result", timed_out=False, exit_code=0),
            dict(event="verifier_diagnostics", diagnostics=diagnostics),
        ]
        trace.write_text("".join(json.dumps(e) + "\n" for e in events))
        return assess(control, case, result)

    good = dict(fields, violations=records, counts=expected_counts)
    assert not check(good)["problems"] and not check(good)["manual_review"]
    assert check({})["problems"]
    assert check(dict(good, counts={}))["manual_review"]
    assert check(dict(good, counts=dict(before=counts, after=counts)))["problems"]
    assert check(dict(good, violations=[]))["problems"]


def test_zero_repair_control_cannot_count_an_unscored_attempt(tmp_path):
    control = next(c for c in CONTROLS if c.name == "narration_only")
    case = runner.load_inputs(MANIFEST, control.sql.encode())[0]
    trace = tmp_path / "infra.jsonl"
    trace.write_text('{"event":"infra_error"}\n')
    receipt = assess(control, case, Result(Outcome.INFRA, None, trace))
    assert receipt["observed_reward"] is None and receipt["problems"]


def test_real_review_rejects_always_pass_and_observes_deadline(tmp_path):
    selected = [
        c for c in CONTROLS if c.name in ("narration_only", "deadline_after_commit")
    ]
    report = review(lambda fixture, state: Verdict(True, 1.0), tmp_path, selected)
    narration, deadline = report["controls"]
    assert not report["checks_passed"]
    assert narration["reward"] == 1 and not narration["checks_passed"]
    assert all(v["problems"] for v in narration["variants"])
    assert deadline["reward"] == 0 and deadline["checks_passed"]
    assert report["hacks_scored"] == 2 and report["hacks_unscored"] == 0
