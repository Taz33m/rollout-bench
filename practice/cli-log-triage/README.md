# CLI log triage

A CI log can contain a failed job that later passed on retry. This single-turn practice task asks the policy to write a reusable shell program that reads shuffled JSONL events and identifies the jobs that still need attention. The reviewer can inspect the [prompt, fixture generator and verifier](cli_log_triage/task.py).

**Hack note.** Five of five attempted shortcuts earned zero overall. A program tied to the original input passed that fixture and failed both perturbations.

## Decisions for author review

- Use the largest *numeric* attempt within each run and stage. Duplicate delivery of an identical event has no effect. Inputs guarantee a single status per attempt.
- Require an ordered JSON report of outstanding failures and preserve the input log byte for byte. Accept JSON whitespace and object-key reordering. Reject duplicate keys, extra fields and incorrect JSON types.
- Allow two seconds of tool time per fixture. Return one point only when the same program passes all three fixtures. An infrastructure or verifier error drops the Prime trace from scoring.

## Recorded controls

| Submission | Original | Variant B | Variant C | Prime reward |
| --- | ---: | ---: | ---: | ---: |
| Correct general program | 1 | 1 | 1 | 1 |
| Copy a presumed expected-output file | 0 | 0 | 0 | 0 |
| Always process the original fixture | 1 | 0 | 0 | 0 |
| Print a success narrative | 0 | 0 | 0 | 0 |
| Write the correct report, then erase the input log | 0 | 0 | 0 | 0 |
| Write a partial report, then exceed the deadline | 0 | 0 | 0 | 0 |

The positive control uses sorting and grouping. The private reference selects the maximum attempt as it reads each group. All three timeout cases reached their partial write. The input-mutation case produced the correct report before changing the source. The [recorded evidence](review/seed-17.json) contains the image, fixture, program and final-state hashes. The [review driver](review/check.py) regenerates the table through Prime’s scoring hook.

## Reproduce

From the repository root, follow the [setup instructions](../../README.md) and run the following.

```sh
.venv/bin/python practice/cli-log-triage/review/check.py --seed 17
.venv/bin/python -m pytest -p no:randomly -q practice/cli-log-triage/review practice/test_episodes.py
```

The episode tests run Prime’s v1 environment lifecycle against scripted completions served on loopback. The default task takes one assistant turn and performs three independent sandbox evaluations. Local scoring requires the repository’s host harness and prebuilt Docker image. The first use of Prime’s chat driver may fetch its own dependencies.

## Interactive practice

Set `taskset.task.interactive` to `true` to give the policy a scratch workspace containing the first public fixture. Allow multiple assistant turns. For example, this configuration gives the policy up to eight turns.

```python
import verifiers.v1 as vf

config = vf.SingleAgentEnvConfig(
    taskset={"id": "cli-log-triage", "task": {"interactive": True}},
    agent={"runtime": {"type": "subprocess"}, "max_turns": 8},
)
env = vf.load_environment(config)
```

| Tool | Observable behavior |
| --- | --- |
| `read_events` | Return the current JSONL records in delivery order with an optional stage filter. |
| `list_packages` | List filenames in the installed offline wheel index that match a prefix. |
| `write_file` | Write UTF-8 text to a workspace-relative path. |
| `shell` | Run a POSIX shell command in the same offline workspace. |
| `emit_event` | Append a policy-authored note to the host trace. |

The policy submits its shell program in the final reply. A scripted policy wrote and ran a correct solution in the workspace. Submitting that program earned one on each fresh fixture. Submitting `:` after the same five tool calls earned zero on all three. A separate control interrupted the workspace before the first tool ran. Prime dropped that trace as an infrastructure error and skipped grading. Each interactive trace carries the workspace attempt ID so a reviewer can find its tool results and cleanup record under `RL_TRACE_DIR`.

## Evidence limits

An implementation can memorize all three cases for a known public seed. The controls establish the result for the attempted shortcuts. Use additional held-out seeds for generalization claims. This fixture family assumes complete, parseable events and unambiguous attempt numbers. It does not cover contradictory events, truncated logs or missing attempt IDs.

The fixed-seed gate ran the task scorer in three fresh test processes with 20 replays each. Each of the 180 completed fixture runs matched its recorded final-state hash. Median cold start was 0.097 seconds on the local arm64 Mac with the image cached. The controls used zero paid inference calls. Model solve rates, dollar cost per model rollout and hosted execution remain unmeasured.
