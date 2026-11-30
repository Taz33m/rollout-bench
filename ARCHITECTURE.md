# Environment architecture

This is the target for the three published environments. The README identifies the pieces exercised in the single-turn scaffold.

| Layer | Contract |
| --- | --- |
| L0 · Task distribution | Use seeded sampling and difficulty tiers. Publish a frozen manifest and its content hash with each version. |
| L1 · Sandbox | Give each rollout a fresh container. Disable network egress, limit wall time, CPU, memory, disk and output bytes, restrict filesystem changes to the workdir and monitor outside writes. |
| L2 · Tools | Expose a shell, file editor, offline package index, domain API and event emitter. Emit a structured trace event for every tool call. |
| L3 · Verifier | Run on the trusted host. Check final state against a reference computed at verification time. Run the original and two perturbed fixtures independently. Keep the reference and expected state outside the agent boundary. Never persist expected state as a fixture. |
| L4 · Reward | Gate reward on exact correctness. Every broken state earns zero. After a pass, the author may award bounded, weighted credit up to the environment’s declared 1.x ceiling. |
| Side rail | Collect L2 and L3 traces, replays, failure tags, latency and cost. Keep diagnostics separate from reward. Emit a trace on every rollout. Infrastructure errors have no score. The multi-turn release must restore a snapshot byte for byte. |

## Order total repair

The [SQL v1 contract](environments/order-total-repair/CONTRACT.md) uses three databases with 200, 800 and 2,000 orders. Totals aggregate the original line items. Every starting total is incorrect. The reward is binary. Per-column and row-membership diagnostics distinguish damage from a no-op. The bundled verifier reads the submitted SQLite state in a disposable offline container. The host computes the reference from the original line items and compares the protected rows.
