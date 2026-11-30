"""Frozen ledger inputs and the host-side report verifier."""

import csv
import hashlib
import io
import json
from pathlib import Path

from harness.verifier import Fixture, Verdict

ROOT = Path(__file__).parent
MANIFEST = ROOT / "manifest.json"
INPUTS = ("source.csv", "posted.csv")
PROGRAM = "reconcile.py"
MAX_PROGRAM_BYTES = 48 * 1024

PROMPT = """Reconcile two accounting exports in the offline workspace. Inspect source.csv and
posted.csv. Each is UTF-8 CSV with the columns account,cents. Each row is a distinct
posting, including repeated rows. For every account, subtract total posted cents from
total source cents. An absent account contributes zero. Preserve account names exactly.
Write report.json as a UTF-8 JSON array of [account, integer_difference] pairs sorted by
account in ascending Unicode order. Omit accounts with zero difference.

Save a standalone UTF-8 Python 3 program as reconcile.py (at most 48 KiB). Keep both
input files byte-identical. You can inspect ledger rows, edit and test files, and save
and restore the latest workspace checkpoint between tools. Call submit_program to
submit the saved program. Only that file is carried into each of three fresh workspaces
with different ledger pairs. All three reports must be exact. The last accepted
submission is graded when you finish. Restoring a checkpoint clears any earlier submission."""


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def fixtures(manifest_hash, program=None):
    raw = MANIFEST.read_bytes()
    if digest(raw) != manifest_hash:
        raise ValueError("ledger manifest changed after task creation")
    manifest = json.loads(raw)
    result = []
    for case in manifest["cases"]:
        files = {}
        for name in INPUTS:
            data = (ROOT / "fixtures" / (case["id"] + "-" + name)).read_bytes()
            if digest(data) != case[name]:
                raise ValueError(f"ledger input hash mismatch: {case['id']}/{name}")
            files[name] = data
        if program is not None:
            files[PROGRAM] = program
        result.append(Fixture(case["id"], files, {"manifest_sha256": manifest_hash}))
    if len(result) != 3 or len({f.id for f in result}) != 3:
        raise ValueError("expected three distinct ledger fixtures")
    return result


def basic_report(fixture):
    balances = {}
    for name, sign in zip(INPUTS, (1, -1), strict=True):
        source = io.StringIO(fixture.files[name].decode("utf-8"), newline="")
        for row in csv.DictReader(source):
            key = row["account"]
            balances[key] = balances.get(key, 0) + sign * int(row["cents"])
    return [[k, v] for k, v in sorted(balances.items()) if v]


def verify(fixture, state):
    from .distribution import currency_report

    reference = (
        currency_report(fixture)
        if fixture.metadata.get("tier") in ("deliveries", "revisions")
        else basic_report(fixture)
    )
    preserved = all(state.files.get(name) == fixture.files[name] for name in INPUTS)
    try:
        report = json.loads(state.files["report.json"].decode("utf-8"))
        # The canonical encoding distinguishes integers, floats and booleans.
        exact = json.dumps(report) == json.dumps(reference)
    except (KeyError, ValueError, RecursionError):
        exact = False
    solved = preserved and exact
    return Verdict(
        solved, float(solved), {"inputs_preserved": preserved, "exact_report": exact}
    )
