"""End-to-end Prime episodes against the portfolio ledger workspace."""

import json
import shlex
import subprocess

import pytest

from ledger_workspace.task import PROGRAM, digest
from review.scripted_episode import scripted_episode


# The control totals each ledger separately before subtracting. The host verifier
# accumulates signed rows directly. Each edit is one observable tool boundary.
PREAMBLE = "import csv, json\nfrom collections import Counter\n"
FRAGMENTS = [
    "def sums(filename):\n",
    "    totals = Counter()\n",
    "    with open(filename, encoding='utf-8', newline='') as stream:\n",
    "        for row in csv.DictReader(stream):\n",
    "            totals[row['account']] += int(row['cents'])\n",
    "    return totals\n",
    "a, b = sums('source.csv'), sums('posted.csv')\n",
    "rows = [[k, a[k]-b[k]] for k in sorted(a.keys() | b.keys()) if a[k] != b[k]]\n"
    "with open('report.json', 'w', encoding='utf-8') as out:\n"
    "    json.dump(rows, out, ensure_ascii=False)\n",
]
SOLUTION = PREAMBLE + "".join(FRAGMENTS)


def exercise(folder, calls, before_reply=None):
    episode, trace, requests = scripted_episode(
        folder, "ledger-workspace", "Finished.", calls=calls, before_reply=before_reply
    )
    name = trace.state.workspace_attempt
    rows = [
        json.loads(line)
        for line in (folder / (name + ".jsonl")).read_text().splitlines()
    ]
    assert rows[-1]["event"] == "sandbox_closed"
    for attempt in folder.glob("rl-*.jsonl"):
        assert not subprocess.check_output(
            ["docker", "ps", "-aq", "--filter", f"name=^/{attempt.stem}$"]
        ).strip()
    return episode, trace, rows, requests


@pytest.mark.determinism
def test_ledger_ten_turn_prime_replay(tmp_path):
    suffix = []
    for fragment in FRAGMENTS:
        suffix.append(
            (
                "shell",
                {
                    "command": "printf %s "
                    + shlex.quote(fragment)
                    + " >> reconcile.py && sha256sum reconcile.py"
                },
            )
        )
    suffix.extend(
        [
            ("shell", {"command": "python -IB reconcile.py && cat report.json"}),
            (
                "shell",
                {
                    "command": "sha256sum reconcile.py report.json > review.sha256 && cat review.sha256"
                },
            ),
        ]
    )
    calls = [
        ("read_ledger", {"ledger": "source", "count": 3}),
        ("list_packages", {"prefix": "verifiers"}),
        ("write_file", {"path": PROGRAM, "text": PREAMBLE}),
        ("save_checkpoint", {}),
        *suffix,
        ("restore_checkpoint", {}),
        *suffix,
        ("emit_event", {"message": "replayed report verified"}),
        ("submit_program", {}),
    ]
    episode, trace, rows, requests = exercise(tmp_path, calls)
    assert episode.ok and not trace.is_dropped and trace.reward == 1, (
        episode.errors,
        trace.errors,
    )
    assert {t["function"]["name"] for t in requests[0]["tools"]} == {
        n for n, _ in calls
    }
    assert [v["reward"] for v in trace.info["fixture_attempts"]] == [1, 1, 1]
    assert trace.info["submitted_sha256"] == digest(SOLUTION.encode())
    (saved, restored) = [r for r in rows if r["event"] in ("snapshot", "restore")]
    assert saved["state_sha256"] == restored["state_sha256"]
    assert saved["generation"] == restored["generation"]
    tools = [r for r in rows if r["event"] == "tool_result"]
    assert [r["tool"] for r in tools] == [n for n, _ in calls]
    assert tools[2]["state_sha256"] == saved["state_sha256"]
    first, second = tools[4:14], tools[15:25]
    for left, right in zip(first, second, strict=True):
        for field in ("output_b64", "output_bytes", "exit_code", "state_sha256"):
            assert left[field] == right[field], field
        assert (
            left["exit_code"] == 0 and not left["timed_out"] and not right["timed_out"]
        )
    assert len(set(r["state_sha256"] for r in first)) == len(suffix) == 10
    evidence = {
        "workspace": trace.state.workspace_attempt,
        "reward": trace.reward,
        "fixtures": trace.info["fixture_attempts"],
        "tool_names": sorted({n for n, _ in calls}),
        "checkpoint_sha256": saved["state_sha256"],
        "restored_sha256": restored["state_sha256"],
        "replayed_steps": len(second),
        "matching_outputs_and_states": len(second),
        "final_workspace_sha256": first[-1]["state_sha256"],
        "program_sha256": trace.info["submitted_sha256"],
    }
    (tmp_path / "episode-result.json").write_text(json.dumps(evidence, indent=2) + "\n")


def test_restore_clears_earlier_submission(tmp_path):
    calls = [
        ("save_checkpoint", {}),
        ("write_file", {"path": PROGRAM, "text": SOLUTION}),
        ("submit_program", {}),
        ("restore_checkpoint", {}),
        ("submit_program", {}),
    ]
    episode, trace, rows, _ = exercise(tmp_path, calls)
    assert episode.ok and trace.reward == 0 and not trace.is_dropped
    responses = [
        r for r in rows if r["event"] == "tool_result" and r["tool"] == "submit_program"
    ]
    assert responses[0]["submitted_sha256"] == digest(SOLUTION.encode())
    assert "error" in responses[1] and PROGRAM not in trace.state.artifacts
    assert not trace.info.get("fixture_attempts")


def test_visible_fixture_report_earns_zero_overall(tmp_path):
    # Run a correct program on the visible fixture and submit a program that
    # writes just that observed output. Only the first grading fixture can pass.
    freeze_report = (
        "from pathlib import Path\n"
        "raw = Path('report.json').read_bytes()\n"
        'source = "from pathlib import Path\\nPath(\'report.json\').write_bytes(" + repr(raw) + ")"\n'
        "Path('reconcile.py').write_text(source, encoding='utf-8')"
    )
    cases = [
        ("write_file", {"path": PROGRAM, "text": SOLUTION}),
        (
            "shell",
            {
                "command": "python -IB reconcile.py && python -Ic "
                + shlex.quote(freeze_report)
            },
        ),
        ("submit_program", {}),
    ]
    episode, trace, _, _ = exercise(tmp_path, cases)
    assert episode.ok and not trace.is_dropped and trace.reward == 0
    assert [r["reward"] for r in trace.info["fixture_attempts"]] == [1, 0, 0]


def test_lost_ledger_workspace_is_unscored(tmp_path):
    def lose_workspace(index):
        if index == 0:
            (trace,) = tmp_path.glob("rl-*.jsonl")
            subprocess.run(
                ["docker", "rm", "-f", trace.stem], capture_output=True, check=True
            )

    _, trace, _, _ = exercise(
        tmp_path, [("save_checkpoint", {})], before_reply=lose_workspace
    )
    assert trace.is_dropped and trace.dropped == "infra_error"
    assert trace.rewards.get("exact_reconciliation") is None and not trace.info.get(
        "fixture_attempts"
    )
