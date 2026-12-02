# reproduce the runs

use python 3.12 and docker with linux containers and cgroup v2. from the repository root, build both images and install the environments.

```sh
docker build -t rl-base:verifiers-0.4.1 image
docker build --target session -t rl-session:verifiers-0.4.1 image
python3.12 -m venv .venv
.venv/bin/python -m pip install -e . pytest==9.2.0
.venv/bin/python -m pip install --no-deps -e ./environments/order-total-repair -e ./environments/ledger-workspace -e ./environments/interval-availability
```

## order total repair

```sh
mkdir -p traces
.venv/bin/python -m order_total_repair.review --trace-dir traces/order-review > traces/order-report.json
```

the run checks 19 submissions on databases with 200, 800 and 2,000 orders. all 57 outcomes matched the scripted expectations. all five designated shortcuts earned zero overall. [task and verifier](../environments/order-total-repair/README.md)

## ledger workspace

```sh
.venv/bin/python -m review.ledger_gate --out traces/ledger-review
```

use a new output directory for each run. the scripted prime episode replays ten tool steps from a saved checkpoint. all ten outputs and state hashes matched. the submitted program passed all three ledger pairs. local arm64 docker started a fresh container in a median of 0.120 seconds over ten runs with the image already present. docker retained zero of the 26 checked container names. [task and resource limits](../environments/ledger-workspace/README.md)

## interval availability

```sh
.venv/bin/python -m interval_availability.review --trace-dir traces/interval-review
```

submit one python program that merges reservations by resource and subtracts blackouts. the host computes the expected output and scores the same program across three frozen fixtures. [task and verifier](../environments/interval-availability/README.md)

## practice tests

```sh
.venv/bin/python -m pip install -e ./practice/cli-log-triage -e ./practice/csv-reconciliation -e ./practice/interval-merging
.venv/bin/python -m pytest -p no:randomly -q
```

## regenerate the terminal gifs

run both tapes from the repository root with [vhs](https://github.com/charmbracelet/vhs) and python 3. the tapes replay selected results from recorded control runs.

```sh
vhs docs/media/order-repair.tape
vhs docs/media/ledger-replay.tape
```
