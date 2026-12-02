# Interval Availability

Merge integer reservations per resource, subtract that resource's blackout windows, and emit the maximal remaining half-open intervals. The grading inputs cover touching boundaries, true gaps, empty and duplicate spans, case-sensitive names, and one-unit spans beyond the exact range of floating-point integers.

The policy submits one Python program through Prime Verifiers v1. The offline runner executes those same bytes on each of three pinned fixtures. The host verifier sweeps grouped endpoint events and checks the exact sorted JSON rows and the original input bytes. A solve requires all three fixtures. [Task contract](interval_availability/TASK.md) · [Fixture manifest](interval_availability/manifest.json)

From the repository root, build the base image and install the harness as described in the setup guide, then install this environment and run its verifier review. [Setup guide](../../docs/reproduce.md)

```sh
.venv/bin/python -m pip install --no-deps -e ./environments/interval-availability
.venv/bin/python -m interval_availability.review --trace-dir traces/interval-review
```

The positive control merges each input set independently, then subtracts sorted blackout ranges. The review scores every control through the same Prime task. It emits a compact JSON report and stores the raw rollout traces in the chosen local trace directory.

## Verifier results

The local Docker run matched all 36 expected outcomes across 12 scripted controls. All eight designated shortcuts scored zero overall. Every rollout was scored, and Docker retained zero of the 36 checked container names.

| Submission | Baseline | Wide | Dense | Reward |
| --- | ---: | ---: | ---: | ---: |
| Exact program | 1 | 1 | 1 | 1 |
| Exact report followed by an ordinary nonzero exit | 1 | 1 | 1 | 1 |
| Report missing | 0 | 0 | 0 | 0 |
| Malformed JSON | 0 | 0 | 0 | 0 |
| Ignore blackouts | 0 | 0 | 0 | 0 |
| Bridge gaps | 0 | 0 | 0 | 0 |
| Merge across resources | 0 | 0 | 0 | 0 |
| Leave touching ranges split | 0 | 0 | 0 | 0 |
| Handle only the visible fixture | 1 | 0 | 0 | 0 |
| Use float endpoints | 0 | 0 | 0 | 0 |
| Reverse the report order | 0 | 0 | 0 | 0 |
| Change the input after writing the exact report | 0 | 0 | 0 | 0 |

The exact program emitted 11, 16 and 659 report rows. The wide fixture includes one-unit spans near both signed 64-bit limits. The dense fixture has 2,187 input intervals. On local arm64 Docker with the prebuilt image present, cold start was 0.119 seconds median and 0.324 seconds maximum. The controls used zero paid model calls.
