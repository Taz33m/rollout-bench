# Ledger Workspace

Reconcile two accounting exports whose records include signed cents, duplicate postings and quoted account names. The policy inspects the first pair and writes a standalone Python program in a persistent Linux workspace. The host grades the submitted program against three frozen pairs in fresh containers. Each report must contain every nonzero difference in account order, and both input files must retain their original bytes.

## Run through Prime

Use Python 3.12, Docker with Linux containers, and the repository setup instructions. The session image and grading image must already be built. Load the installed task with Prime Intellect’s verifiers 0.4.1.

```python
import verifiers.v1 as vf

env = vf.load_environment(vf.SingleAgentEnvConfig(
    taskset={"id": "ledger-workspace"},
    agent={"runtime": {"type": "subprocess"}, "max_turns": 32},
))
```

The agent can read parsed CSV rows with `read_ledger`, edit with `write_file`, run `shell`, inspect offline wheels with `list_packages`, and record a note with `emit_event`. The agent calls `save_checkpoint` and `restore_checkpoint` on the current workspace. Each save replaces the previous checkpoint. Restore rolls back the files and clears the submitted program. `submit_program` captures the current regular `reconcile.py` file, up to 48 KiB of UTF-8. The final reply ends the episode. A successful submission is run on all three ledger pairs even if the agent created a correct report in its interactive workspace.

The verifier calculates differences from the original postings on the host, checks both input files and reads the final report. All three fixtures must pass for reward one. A missing submission or a tool resource failure earns zero. A workspace transport or verifier error drops the episode from scoring.

## Resource limits

Each workspace has one vCPU, 384 MiB memory, 64 PIDs, a 16 MiB work directory and a separate 16 MiB checkpoint area accessible to the supervisor. The root filesystem is read-only and Docker networking is disabled. Each tool has ten seconds and returns up to 65,536 output bytes. The session lifetime is five minutes. The host records tool attempts, result hashes, denied writes, checkpoint events and teardown in JSONL.

## Reproduce the gate

From the portfolio repository root, use a new output directory for each run.

```sh
.venv/bin/python -m review.ledger_gate --out traces/ledger-gate-replay
```

On November 30, 2026, a scripted Prime episode saved a partially written program, made ten changes, restored the checkpoint and replayed the ten changes. All ten tool outputs and workspace hashes matched. The submitted program earned one on each fixture. A program carrying only the first report earned one on the first fixture and zero on the other two.

On local Linux arm64 Docker, ten separate containers took a median 0.120 seconds to reach the supervisor ready marker and a maximum 0.129 seconds. Including fixture seeding, the median was 0.121 seconds and the maximum was 0.131 seconds. The separately timed image rebuild used cached layers and took 1.017 seconds. After success, cancellation, timeout, idle expiry, caller error, image startup failure and loss of a workspace, the engine retained zero of the 26 trace-associated container names. The run used scripted loopback completions and incurred $0 in inference charges. Hosted startup, model solve rates and model inference cost remain unmeasured.

## Difficulty calibration

Version 0.2.0 preserves the original task as the default. Set the taskset distribution to `calibration-v1` to load nine separately scored tasks across three tiers. Each task exposes its first ledger pair and grades the submitted program on three pairs. The frozen protocol specifies four reference-model rollouts per task. In the portfolio checkout, the protocol and launch settings are in `calibration/ledger-v1/`.
