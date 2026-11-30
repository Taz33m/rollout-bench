# Ledger Workspace reference run

**Prepared on November 30, 2026.** The nine tasks and run configuration were frozen before collecting policy samples. The model is Qwen3.5-9B Flex, served by Prime Inference. Tool use and grading run in local Docker. The reference run is pending. Model solve rates and per-rollout charges are unmeasured.

| Tier | Reconciliation problem | Tasks | Rollouts |
| --- | --- | ---: | ---: |
| Basic | Sum every signed posting per account, subtracting the posted ledger. Duplicate rows count. | 3 | 12 |
| Deliveries | Keep booked postings, deduplicate repeated deliveries within each file and reconcile each account and currency separately. | 3 | 12 |
| Revisions | Apply the batch cutoff first. Select the highest numeric revision per file and posting, honor voids, then reconcile accounts and currencies. | 3 | 12 |

Each tier uses seeds 17, 41 and 73. Each task has one visible fixture and two perturbations. The same program must pass all three to earn one solve. The manifest pins all 54 CSV byte streams and all nine prompts. The plan maps Prime task hashes to tiers, and the freeze file pins the verifier, environment code, analysis code, settings and package versions. [Input manifest](../../environments/ledger-workspace/ledger_workspace/calibration-v1.json) · [Hash and pricing record](freeze.json) · [Run settings](run.toml)

## Offline checks

The independent SQLite control earned one on all 27 fixture evaluations. A program omitting one required rule per tier earned zero on all 27. A scripted local Prime episode inspected a revisions ledger via the tool server, submitted its program and passed all three replays. The report was separately exercised with temporary test data to check the solve-rate calculation, incomplete runs and missing cost records. These checks contribute zero model samples. [Local controls](../../tests/test_ledger_calibration.py)

## Run from the portfolio checkout

Install the environment and both Docker images using the repository setup instructions. Check the installed package and ask Prime's runner to resolve the configuration offline.

```sh
.venv/bin/python -m review.ledger_calibration check
```

When ready to spend Prime inference credit, launch the frozen configuration. The launcher reads the Prime key from the environment or the signed-in local CLI configuration. The run directory is `traces/ledger-calibration/reference-v1`. Prime refuses to overwrite existing episode results.

```sh
.venv/bin/python -m review.ledger_calibration run
.venv/bin/python -m review.ledger_calibration report
```

## Reading the results

The run requests four independent samples per task at temperature 0.7, with up to 12 model turns. Pass@1 is the mean of the per-task solve rates, with equal weight per task and per tier. The report also gives pass@2 and pass@4 using sampling without replacement from each task's four attempts. An incomplete run reports its scored counts and exclusions. The gate gets a verdict once all 36 episodes are scored. It passes if the mean lies within 0.20–0.60 inclusive and at least two observed tier rates differ. Twelve attempts per tier give coarse resolution, and a difference of one solve is about eight percentage points. These are operating measurements for one model and nine tasks.

The report lists the mean provider-reported inference charge per attempted rollout overall and by tier when all relevant calls have cost data. It reports a separately labeled estimate from token counts and the frozen Prime rate card. Local Docker and electricity are outside both inference figures. At freeze time, input, cached input and output were respectively $0.0425, $0.03825 and $0.0625 per million tokens. [Prime model catalog](https://api.pinference.ai/api/v1/models)

If a later model saturates the basic tier, publish a new distribution with more revision-history tasks. Keep this version and its recorded results available for comparison.
