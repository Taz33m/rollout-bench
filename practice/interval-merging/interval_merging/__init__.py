"""Compute occupied half-open time ranges independently for each resource."""

import random

import verifiers.v1 as vf
from verifiers.v1.harnesses.null import NullHarness
from harness.reports import ReportTask, SeedConfig, report_data

DIRECTIONS = """Each input case contains reservations [resource, start, end].
Coordinates are integers and intervals are half-open [start,end). For each resource
return the maximal occupied intervals. Merge overlapping or touching intervals.
Ignore empty intervals and repeated copies. Keep resources separate. Return one
JSON object keyed by case, with an array of [resource,start,end] rows for each
case, sorted by resource name then numeric start. Return only that object."""


def cases(seed):
    data = {}
    for index, key in enumerate(("A", "B", "C")):
        rng = random.Random(f"interval-merging-v1/{seed}/{index}")
        start = rng.randrange(-25, 5)
        a, b, c, d, e = [rng.randint(1, 6) for _ in range(5)]
        middle, end = start + a + b, start + a + b + c
        room, other = [f"{p}-{rng.randrange(10000)}" for p in ("lab", "desk")]
        rows = [
            [room, start, middle],
            [room, middle, end],
            [room, start, start + a],
            [room, end + d, end + d + e],
            [room, end, end],
            [room, start, middle],
            [other, start - 1, start + a],
            [other, start, start + a + b],
        ]
        if index == 1:
            rows.append([room, end, end + d])
        elif index == 2:
            rows.extend([[other, end + 1, end + 4], [other, end + 4, end + 4]])
        rng.shuffle(rows)
        data[key] = {"reservations": rows}
    return data


class IntervalTask(ReportTask):
    def expected_case(self, inputs):
        merged = []
        for resource, start, end in sorted(inputs["reservations"]):
            if start == end:
                continue
            if merged and merged[-1][0] == resource and start <= merged[-1][2]:
                merged[-1][2] = max(merged[-1][2], end)
            else:
                merged.append([resource, start, end])
        return merged


class IntervalTaskset(vf.Taskset[IntervalTask, SeedConfig]):
    def load(self):
        seed = self.config.seed
        return [
            IntervalTask(
                report_data("interval-merging", seed, DIRECTIONS, cases(seed)),
                self.config.task,
            )
        ]


__all__ = ["IntervalTaskset", "NullHarness"]
