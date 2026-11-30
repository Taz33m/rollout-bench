"""Input distribution and transport acceptance. No product verifier lives here."""

import json
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from order_total_repair import runner
from order_total_repair.runner import load_inputs

ROOT = Path(runner.__file__).parent


def test_frozen_inputs_and_skew():
    for fixture in load_inputs(ROOT / "manifest.json", b"SELECT 1;"):
        db = sqlite3.connect(":memory:")
        try:
            db.deserialize(fixture.files["orders.sqlite"])
            by_order = db.execute("""
                SELECT o.total_cents, COUNT(li.id), COALESCE(SUM(li.quantity*li.unit_price_cents),0)
                FROM orders o LEFT JOIN line_items li ON li.order_id=o.id GROUP BY o.id
            """).fetchall()
        finally:
            db.close()
        assert all(stored != subtotal for stored, _, subtotal in by_order)
        assert any(count == 0 for _, count, _ in by_order)
        assert sum(count >= 50 for _, count, _ in by_order) == (
            10 if fixture.id == "skewed" else 0
        )


def test_manifest_command_replays_identical_sql_and_transports_diagnostics(tmp_path):
    sql = tmp_path / "input.sql"
    sql.write_text("PRAGMA user_version=17;")
    wire_control = tmp_path / "wire_control.py"
    wire_control.write_text("""
from harness.verifier import Verdict

def verify(fixture, state):
    # SQLite's fixed header user_version field verifies that the submitted
    # statement actually ran. This control deliberately cannot award a pass.
    assert int.from_bytes(state.files["orders.sqlite"][60:64], "big") == 17
    return Verdict(False, 0.0, {"probe": "sql_ran"})
""")
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "runner.py"),
            "--sql",
            str(sql),
            "--verifier",
            str(wire_control),
            "--trace-dir",
            str(tmp_path / "traces"),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1, result.stderr + result.stdout
    report = json.loads(result.stdout)
    assert report["reward"] == 0 and [r["id"] for r in report["variants"]] == [
        "small",
        "medium",
        "skewed",
    ]
    program_hashes = set()
    for row in report["variants"]:
        events = [
            json.loads(line) for line in Path(row["trace"]).read_text().splitlines()
        ]
        assert any(e.get("diagnostics") == {"probe": "sql_ran"} for e in events)
        program_hashes.add(events[0]["fixture_metadata"]["submission_sha256"])
    assert len(program_hashes) == 1
    assert (
        report["verifier_sha256"]
        == hashlib.sha256(wire_control.read_bytes()).hexdigest()
    )


def test_verifier_digest_identifies_executed_bytes_after_same_size_edit(tmp_path):
    path = tmp_path / "evidence_probe.py"
    for label in ("first", "other"):
        source = f"def verify(*args): return '{label}'\n".encode()
        path.write_bytes(source)
        os.utime(path, (1700000000, 1700000000))
        verify, digest = runner.load_author_verifier(path)
        assert verify() == label and digest == hashlib.sha256(source).hexdigest()


@pytest.mark.parametrize(
    "failure",
    ["missing_verifier", "invalid_verifier", "bad_manifest", "trace_directory"],
)
def test_manifest_cli_returns_an_unscored_error(tmp_path, failure, monkeypatch):
    sql = tmp_path / "test.sql"
    sql.write_text("SELECT 1;")
    verifier = tmp_path / "verifier.py"
    monkeypatch.setenv("ORDER_TOTAL_VERIFIER", str(verifier))
    args = ["--sql", str(sql)]
    expected = "verifier_error"
    if failure == "invalid_verifier":
        verifier.write_text("verify = 1")
    elif failure == "bad_manifest":
        args.extend(["--manifest", str(tmp_path / "missing.json")])
        expected = "infra_error"
    elif failure == "trace_directory":
        verifier.write_text(
            "def verify(fixture, state): raise AssertionError('unexpected grading')"
        )
        args.extend(["--trace-dir", str(sql)])
        expected = "infra_error"
    proc = subprocess.run(
        [sys.executable, "-m", "order_total_repair.runner", *args],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2, proc.stderr
    result = json.loads(proc.stdout)
    assert result["outcome"] == expected and result["reward"] is None
    assert result["variants"] == [] and result["detail"]


def test_prime_sql_task_waits_for_independent_verifier(tmp_path, monkeypatch):
    import asyncio
    import verifiers.v1 as vf
    from harness.replay import scripted_trace

    env = vf.load_environment(
        vf.SingleAgentEnvConfig(taskset={"id": "order-total-repair"})
    )
    (task,) = env.taskset
    trace = scripted_trace(task, "SELECT 1;")
    monkeypatch.setenv("ORDER_TOTAL_VERIFIER", str(tmp_path / "missing.py"))
    with pytest.raises(vf.TaskError):
        asyncio.run(task.score(trace))
    assert trace.dropped == "verifier_error" and not trace.info.get("fixture_attempts")
