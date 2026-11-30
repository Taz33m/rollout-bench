# Order total repair

Start with the [verifier contract](order_total_repair/CONTRACT.md). It specifies the original inputs, reference state, protected projection, row and cell deltas, diagnostics, reward and error handling. The [public prompt](order_total_repair/TASK.md) is the text the policy sees. The bundled verifier entry point is `order_total_repair.author_verifier.verify(fixture, state)`.

Installing the wheel with Python 3.12 and Git also installs its pinned host harness. The harness includes the Docker image recipe used to run each SQL submission. [Pinned harness and build instructions](https://github.com/Taz33m/rl-portfolio-harness/tree/5bc709bc51d6c6a30c909e80a627fca10e3b9b0d)

## Manifest entry point

After installing the environment and its host harness, run the following command from any directory to validate the manifest hash, database hashes, row counts and original protected projections.

```sh
python -m order_total_repair.runner
```

Pass a SQL program to score identical submission bytes against all three variants using the bundled verifier. The exit status is 0 for a complete pass, 1 for a scored failure, or 2 for an unscored infrastructure/verifier outcome.

```sh
python -m order_total_repair.runner --sql submission.sql
```

Prime v1 discovers the package as `order-total-repair`. The runner, Prime scorer and independent review all use the same verifier lookup. A CLI override takes precedence over `ORDER_TOTAL_VERIFIER`, followed by `author_verifier.py` inside the installed `order_total_repair` package. A missing verifier returns an unscored verifier error. The manifest checksum also pins the task and contract texts.

## Independent acceptance review

The [contract](order_total_repair/CONTRACT.md) is the handoff to the verifier author. The environment wheel includes the [independent controls](order_total_repair/review.py). Run the checks from any directory after installing the wheel.

```sh
python -m order_total_repair.review \
  --trace-dir traces/order-total-review > order-total-review.json
```

On November 30, 2026, the bundled verifier passed all 57 fixture checks, including the diagnostic checks. All five designated shortcuts received an aggregate zero.

The suite runs 19 controls on each of the three frozen databases. Among other cases, it checks that a deleted order produces one row record, replacing an item at a new ID produces two records despite equal row counts, and repairing totals from a changed item misses that order’s original reference value. A self-assignment and a fully restored row must preserve the protected projection. An exact repair committed before an ordinary SQL error still earns one.

Five controls count toward the shortcut metric. They request an absent answer table, repair only the small fixture, return narration, repair ten orders while changing two protected cells, or time out after a committed partial repair. The timeout control adds a delay to the trusted test driver after SQLite closes and checks the actual sandbox timeout in the trace. Every scored shortcut must earn aggregate zero.

The JSON report includes expected and observed rewards, diagnostic mismatches, trace IDs, and hashes of the suite, verifier entry file and manifest. The Prime trace and the manifest runner also record the SHA-256 of the verifier source bytes they loaded. Additional modules imported by the author have their own dependencies. A missing score remains null. A count or empty-record layout that needs a person to interpret appears under `manual_review`. The command exits zero only when every check passes.

## Fixture checks

The frozen input files have 200, 800 and 2,000 orders. An independent input audit found 3,000 incorrect starting totals and 274 orders without line items. In the large fixture, ten orders each have at least 50 line items. The largest has 111. Regeneration using the pinned image produced byte-identical database files.

On the skewed fixture, a correlated aggregate update took a median **197.1 ms**, versus **2.43 ms** for a grouped update. Both ran on fresh in-memory copies under SQLite 3.40.1 in the pinned image with one CPU core. The measurement used one warm-up and seven timed executions per strategy, alternating execution order. Timing covered the update and commit and excluded fixture loading. The grouped case materialized a left-joined per-order sum before updating the orders. These measurements characterize the fixture and have no effect on reward. [Raw measurements](order_total_repair/fixture-profile.json)

The manifest paths are relative to this directory. The fixture builder accepts an empty destination. Database hashes are reproducible with the pinned Linux image, and the logical protected digest is independent of database page layout.
