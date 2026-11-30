"""Offline controls for the frozen distribution. No model client is constructed."""

import asyncio
import json
from pathlib import Path
import pytest
import verifiers.v1 as vf

from harness.prime_tools import WorkspaceState
from harness.replay import scripted_trace
from ledger_workspace import distribution
from ledger_workspace.task import PROGRAM

# An independent SQLite window query reconstructs each posting before aggregation.
CONTROL = """import csv, json, sqlite3
db = sqlite3.connect(':memory:')
db.execute('create table p(side integer, id text, rev integer, batch integer, status text, account text, cur text, cents integer)')
for fname,side in [('source.csv',1),('posted.csv',-1)]:
    with open(fname, newline='', encoding='utf-8') as stream:
        rows = csv.DictReader(stream)
        for n,r in enumerate(rows):
            db.execute('insert into p values(?,?,?,?,?,?,?,?)', (side,r.get('posting_id', str(n)),int(r.get('revision',1)),int(r.get('batch',0)),r.get('status','booked'),r['account'],r.get('currency',''),int(r['cents'])))
sql = '''WITH ranked AS (
  SELECT *, ROW_NUMBER() OVER(PARTITION BY side,id ORDER BY rev DESC) rn
  FROM p WHERE batch<=?
)
SELECT account, cur, SUM(side*cents) FROM ranked WHERE rn=1 AND status='booked'
GROUP BY account,cur HAVING SUM(side*cents)<>0 ORDER BY account,cur'''
rows = db.execute(sql,(CUTOFF,)).fetchall()
with open('report.json', 'w', encoding='utf-8') as out:
    json.dump([r if r[1] else (r[0],r[2]) for r in rows],out)
"""


def distribution_env():
    return vf.load_environment(
        vf.SingleAgentEnvConfig(
            taskset={"id": "ledger-workspace", "distribution": "calibration-v1"}
        )
    )


@pytest.mark.parametrize("tier", distribution.TIERS)
def test_calibration_positive_and_rule_omission(tmp_path, monkeypatch, tier):
    monkeypatch.setenv("RL_TRACE_DIR", str(tmp_path))
    manifest = json.loads(distribution.MANIFEST.read_text())["tasks"]
    tasks = [
        t for t in distribution_env().taskset if manifest[t.data.id]["tier"] == tier
    ]
    assert len(tasks) == 3
    for task in tasks:
        program = CONTROL.replace("CUTOFF", str(manifest[task.data.id]["cutoff"]))
        broken = {
            "basic": program.replace("SUM(side*cents)", "SUM(cents)"),
            "deliveries": program.replace("rn=1 AND ", ""),
            "revisions": program.replace("batch<=?", "batch>=0 AND ?>=0"),
        }[tier]
        for source, score in ((program, 1), (broken, 0)):
            trace = scripted_trace(task, "Done.")
            trace.state = WorkspaceState(
                workspace_attempt="scripted-local-control",
                artifacts={PROGRAM: source.encode()},
            )
            asyncio.run(task.score(trace))
            assert trace.rewards["exact_reconciliation"].score == score
            assert [r["reward"] for r in trace.info["fixture_attempts"]] == [score] * 3
            assert not trace.is_dropped


def test_task_hashes_and_frozen_plan():
    repo = Path(__file__).resolve().parents[1]
    plan = json.loads((repo / "calibration/ledger-v1/plan.json").read_text())
    specs = json.loads(distribution.MANIFEST.read_text())["tasks"]
    tasks = list(distribution_env().taskset)
    assert {t.hash: specs[t.data.id]["tier"] for t in tasks} == plan["tasks"]
    assert len(tasks) == 9
    for t in tasks:
        fixtures = distribution.task_inputs(t.data)
        assert len(fixtures) == 3
        assert all(set(f.files) == {"source.csv", "posted.csv"} for f in fixtures)


def test_after_run_cost_and_gate_from_temporary_wire_rows(tmp_path, monkeypatch):
    import review.ledger_calibration as audit
    from verifiers.v1.task import task_key

    protocol = audit.check()
    config = {"model": protocol["prime_model"], "num_rollouts": 4}
    monkeypatch.setattr(audit, "dry_config", lambda: config)
    dest = tmp_path / "configs/resolved"
    dest.mkdir(parents=True)
    (dest / "run.json").write_text(json.dumps(config))
    rows = []
    for task in distribution_env().taskset:
        raw = task.data.model_dump(mode="json", exclude_none=True)
        taskref = {"type": "LedgerTask", "data": raw, "hash": task_key(raw)}
        assert taskref["hash"] == task.hash
        tier = raw["id"].split("-")[-2]
        for k in range(4):
            key = f"{raw['id']}-{k}"
            score = int(k < {"basic": 4, "deliveries": 2, "revisions": 0}[tier])
            run = {"type": "eval", "id": "local-report-test"}
            trace = {
                "id": "trace-" + key,
                "task": taskref,
                "agent": {"config": {}},
                "run": run,
                "ok": True,
                "calls": [
                    {
                        "model": protocol["prime_model"],
                        "usage": {
                            "prompt_tokens": 100,
                            "completion_tokens": 20,
                            "cached_input_tokens": 10,
                            "cost": 0.00004,
                        },
                    }
                ],
                "info": {"verifier_sha256": distribution.grader_digest()},
                "rewards": {"exact_reconciliation": {"score": score, "weight": 1.0}},
            }
            rows.append(
                {
                    "id": key,
                    "run": run,
                    "env": {"id": "ledger-workspace"},
                    "task": taskref,
                    "ok": True,
                    "traces": [trace],
                }
            )

    def write():
        (tmp_path / "traces.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in rows)
        )

    write()
    report = audit.report(tmp_path, protocol)
    assert report["gate"] == {
        "complete": True,
        "mean_solve_rate": 0.5,
        "in_target": True,
        "nonflat": True,
        "passed": True,
    }
    assert report["inference_cost"]["mean_usd_per_attempt"] == "0.00004"
    assert (
        report["estimated_inference_cost_at_frozen_rates"]["mean_usd_per_attempt"]
        == "0.0000058825"
    )
    rows[0]["traces"][0]["calls"][0]["usage"].pop("cost")
    rows[1]["traces"][0]["dropped"] = "infra_error"
    write()
    report = audit.report(tmp_path, protocol)
    assert report["gate"]["passed"] is None
    assert report["inference_cost"]["mean_usd_per_attempt"] is None
    assert report["excluded"] == {"infra_error": 1}


def test_revisions_workspace_through_prime_tools(tmp_path):
    from review.scripted_episode import scripted_episode

    task_id = "ledger-cal-v1-revisions-41"
    spec = json.loads(distribution.MANIFEST.read_text())["tasks"][task_id]
    program = CONTROL.replace("CUTOFF", str(spec["cutoff"]))
    calls = [
        ("read_ledger", {"ledger": "source", "count": 1}),
        ("write_file", {"path": PROGRAM, "text": program}),
        ("submit_program", {}),
    ]
    episode, trace, requests = scripted_episode(
        tmp_path,
        "ledger-workspace",
        "Finished.",
        taskset_options={"distribution": "calibration-v1"},
        task_id=task_id,
        calls=calls,
    )
    assert episode.ok and not trace.is_dropped and trace.reward == 1
    assert trace.task.data.id == task_id
    assert trace.info["verifier_sha256"] == distribution.grader_digest()
    assert [r["reward"] for r in trace.info["fixture_attempts"]] == [1, 1, 1]
    observation = next(m for m in requests[1]["messages"] if m["role"] == "tool")
    (row,) = json.loads(json.loads(observation["content"])["output"])
    assert {"posting_id", "revision", "batch", "status", "currency"} <= row.keys()
