"""Reconcile signed integer cents between two CSV ledgers."""

import csv
import io
import random

import verifiers.v1 as vf
from verifiers.v1.harnesses.null import NullHarness
from harness.reports import ReportTask, SeedConfig, report_data

DIRECTIONS = """Reconcile each pair of CSV ledgers. Both use RFC-style CSV quoting and
the columns account and cents. Each row is a separate posting. For each account
sum all signed integer cents in source and subtract all signed cents in posted.
An absent account has zero cents. Preserve account names exactly. Omit zero
differences. Return one JSON object keyed by case. Each value is an array of
[account, difference_in_cents] rows sorted by account in ascending string order.
Use integer numbers and return only the JSON object."""


def ledger(rows, rng):
    rng.shuffle(rows)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\r\n")
    writer.writerow(["account", "cents"])
    writer.writerows(rows)
    return stream.getvalue()


def cases(seed):
    data = {}
    for index, key in enumerate(("A", "B", "C")):
        rng = random.Random(f"csv-reconciliation-v1/{seed}/{index}")
        amount, adjustment, credit = rng.sample(range(1, 10000), 3)
        suffix = f"-{rng.randrange(100000)}"
        a, b, c, d = [
            v + suffix for v in ("fees, local", 'rebate "A"', "cash", "reserve")
        ]
        source = [(a, amount), (a, -adjustment), (b, -credit), (c, amount), (c, credit)]
        posted = [(a, amount), (b, -credit), (c, amount + credit), (d, -adjustment)]
        if index == 1:
            source, posted = posted, source
        if index == 2:
            source.append((b, adjustment))
        data[key] = {"source": ledger(source, rng), "posted": ledger(posted, rng)}
    return data


class ReconcileTask(ReportTask):
    def expected_case(self, inputs):
        balances = {}
        for name, sign in (("source", 1), ("posted", -1)):
            for row in csv.DictReader(io.StringIO(inputs[name], newline="")):
                account = row["account"]
                balances[account] = balances.get(account, 0) + sign * int(row["cents"])
        return [
            [account, cents] for account, cents in sorted(balances.items()) if cents
        ]


class ReconcileTaskset(vf.Taskset[ReconcileTask, SeedConfig]):
    def load(self):
        seed = self.config.seed
        return [
            ReconcileTask(
                report_data("csv-reconciliation", seed, DIRECTIONS, cases(seed)),
                self.config.task,
            )
        ]


__all__ = ["ReconcileTaskset", "NullHarness"]
