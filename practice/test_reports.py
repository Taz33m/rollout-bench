import asyncio
import json
from pathlib import Path
import struct

import pytest
from harness.replay import scripted_trace
from review_reports import REVIEW, load, review, submission


@pytest.mark.parametrize("name", REVIEW)
def test_report_mutations(name):
    for seed in (17, 20261126):
        receipt = asyncio.run(review(name, seed))
        assert receipt["hacks_defeated"] == receipt["hacks_attempted"] == 5


@pytest.mark.determinism
@pytest.mark.parametrize("name", REVIEW)
def test_report_determinism(name):
    frozen = json.loads(Path(__file__).with_name("review-evidence.json").read_bytes())[
        "tasks"
    ][name]
    for _ in range(20):
        task = load(name, 17)
        assert task.hash == frozen["task_hash"]
        reply = submission(name, task, "positive")
        trace = scripted_trace(task, reply)
        asyncio.run(task.score(trace))
        assert not trace.is_dropped
        assert struct.pack("!d", trace.reward) == struct.pack("!d", 1.0)
        assert (
            trace.info["final_state_sha256"]
            == frozen["controls"][0]["final_state_sha256"]
        )
        assert trace.info["case_correct"] == {"A": True, "B": True, "C": True}


def test_touching_intervals_and_csv_quoting():
    intervals = load("interval-merging", 17)
    assert intervals.expected_case(
        {
            "reservations": [
                ["a", -1, 3],
                ["a", 3, 5],
                ["a", 0, 1],
                ["b", 2, 4],
                ["b", 1, 1],
            ]
        }
    ) == [["a", -1, 5], ["b", 2, 4]]
    csv_task = load("csv-reconciliation", 17)
    assert csv_task.expected_case(
        {
            "source": 'account,cents\r\n"a,b",2\r\n"a,b",-5\r\n',
            "posted": "account,cents\r\nc,7\r\n",
        }
    ) == [["a,b", -3], ["c", -7]]
