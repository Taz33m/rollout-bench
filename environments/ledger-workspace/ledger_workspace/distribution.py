"""The opt-in calibration distribution. The manifest pins every generated export."""

import csv
from collections import Counter
import io
import json
from pathlib import Path
import random

from harness.verifier import Fixture
from .task import INPUTS, PROGRAM, PROMPT, digest

MANIFEST = Path(__file__).with_name("calibration-v1.json")
TIERS = ("basic", "deliveries", "revisions")
SEEDS = (17, 41, 73)
VARIANTS = ("visible", "mirror", "shifted")
CORE = """Read source.csv and posted.csv as UTF-8 CSV. Subtract posted amounts from
source amounts per (account, currency). Keep exact strings and signed integer cents.
An absent key contributes zero. Write report.json as a UTF-8 JSON array of
[account, currency, difference] rows sorted by account, then currency, in ascending
Unicode order. Omit zero differences; never net different currencies together."""
RULES = {
    "deliveries": """Within each file, count each posting_id only once. Repeated deliveries
of an ID in the same file are identical. Count only status 'booked'; ignore 'pending'.
IDs may recur independently across the two files.""",
    "revisions": """Within each file, first discard rows with integer batch above {cutoff}.
For each posting_id, use its highest numeric revision among the remaining rows.
Identical redeliveries of a revision count once. A winning status of 'void' contributes
nothing; 'booked' contributes its winning account, currency and cents. Each revision
is a full replacement. Do not fall back to an older revision after a void.
The two files have independent ID namespaces.""",
}


def prompt(tier, cutoff):
    if tier == "basic":
        return PROMPT
    submit = PROMPT[PROMPT.index("Save a standalone") :]
    return CORE + "\n" + RULES[tier].format(cutoff=cutoff) + "\n\n" + submit


def export_pair(tier, seed, variant):
    """Make a reproducible pair with shared IDs, cancellations and one-sided keys."""
    rng = random.Random(f"ledger-calibration/v1/{tier}/{seed}/{variant}")
    cutoff = 10 + seed % 9
    names = ["Fees, local", 'Rebate "A"', "cash", " cash", "Réserve", "carry\nforward"]
    currencies = ("USD", "EUR", "GBP")
    result = {}
    for side, filename in enumerate(INPUTS):
        rows = []
        for i in range(18 + 7 * VARIANTS.index(variant)):
            key = f"p{i:03}"
            name = names[i % len(names)]
            curr = currencies[(i // 2 + side) % 3]
            cents = rng.randrange(-3000, 3001)
            if tier == "basic":
                header = ("account", "cents")
                rows.extend([(name, cents), (name, cents), (name, -17)])
            elif tier == "deliveries":
                header = ("posting_id", "status", "account", "currency", "cents")
                row = (key, "pending" if i % 4 == 1 else "booked", name, curr, cents)
                rows.extend([row] * (1 + i % 3))
            else:
                header = (
                    "posting_id",
                    "revision",
                    "batch",
                    "status",
                    "account",
                    "currency",
                    "cents",
                )
                initial = (key, 2, cutoff - 2, "booked", name, curr, cents)
                changed = (
                    key,
                    10,
                    cutoff,
                    "void" if i % 4 == 0 else "booked",
                    names[(i + 1) % len(names)],
                    curr,
                    cents + 37,
                )
                future = (key, 12, cutoff + 1, "booked", name, curr, -cents)
                rows.extend(
                    [initial, changed, changed, future] if i % 5 else [initial, future]
                )
        # An exactly offset account and a side-specific account in every pair.
        for label, amount in (("balanced", 23), (filename, -91)):
            if tier == "basic":
                rows.append((label, amount))
            elif tier == "deliveries":
                rows.append((label, "booked", label, "USD", amount))
            else:
                rows.append((label, 1, cutoff, "booked", label, "USD", amount))
        rng.shuffle(rows)
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(header)
        writer.writerows(rows)
        result[filename] = output.getvalue().encode()
    return result


def task_inputs(data, program=None):
    from .task import fixtures

    if data.id == "ledger-workspace-v1":
        return fixtures(data.manifest_sha256, program)
    raw = MANIFEST.read_bytes()
    if digest(raw) != data.manifest_sha256:
        raise ValueError("calibration manifest changed after task creation")
    spec = json.loads(raw)["tasks"][data.id]
    result = []
    for case in spec["cases"]:
        files = export_pair(spec["tier"], spec["seed"], case["id"])
        if {k: digest(v) for k, v in files.items()} != case["sha256"]:
            raise ValueError(f"frozen exports changed for {data.id}/{case['id']}")
        if program is not None:
            files[PROGRAM] = program
        result.append(
            Fixture(
                case["id"],
                files,
                {
                    "tier": spec["tier"],
                    "cutoff": spec["cutoff"],
                    "task": data.id,
                    "manifest_sha256": data.manifest_sha256,
                },
            )
        )
    return result


def grader_digest():
    # Pin both the binary gate and the tier-specific reference logic.
    from . import task

    return digest(
        bytes.fromhex(digest(Path(task.__file__).read_bytes()))
        + bytes.fromhex(digest(Path(__file__).read_bytes()))
    )


def currency_report(fixture):
    balances = Counter()
    for filename, sign in zip(INPUTS, (1, -1), strict=True):
        rows = csv.DictReader(io.StringIO(fixture.files[filename].decode(), newline=""))
        latest = {}
        for row in rows:
            if (
                fixture.metadata["tier"] == "revisions"
                and int(row["batch"]) > fixture.metadata["cutoff"]
            ):
                continue
            key = row["posting_id"]
            revision = int(row.get("revision", 0))
            if key not in latest or revision > latest[key][0]:
                latest[key] = (revision, row)
        for _, row in latest.values():
            if row["status"] == "booked":
                balances[row["account"], row["currency"]] += sign * int(row["cents"])
    return [
        [name, currency, value]
        for (name, currency), value in sorted(balances.items())
        if value
    ]
