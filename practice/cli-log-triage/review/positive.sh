python - <<'PY'
import json
from itertools import groupby
from pathlib import Path

rows = [json.loads(line) for line in Path("events.jsonl").read_text().splitlines()]
rows.sort(key=lambda r: (r["run"], r["stage"], -r["attempt"]))
failed = []
for (run, stage), attempts in groupby(rows, key=lambda r: (r["run"], r["stage"])):
    last = next(attempts)
    if last["status"] == "fail":
        failed.append(dict(run=run, stage=stage, attempt=last["attempt"]))
Path("report.json").write_text(json.dumps({"failed": failed}, sort_keys=True))
PY
