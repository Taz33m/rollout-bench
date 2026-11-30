"""Build public inputs and pre-rollout metadata. No expected output is written."""

import argparse
import hashlib
import json
from pathlib import Path
import random
import sqlite3

ROOT = Path(__file__).resolve().parent
SCHEMA = """CREATE TABLE orders (
  id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL,
  created_at TEXT NOT NULL, status TEXT NOT NULL,
  total_cents INTEGER NOT NULL);
CREATE TABLE line_items (
  id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL,
  quantity INTEGER NOT NULL, unit_price_cents INTEGER NOT NULL);"""
VARIANTS = (("small", 200, 41), ("medium", 800, 83), ("skewed", 2000, 137))


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(db):
    projection = [
        [
            "orders",
            *map(
                list,
                db.execute(
                    "SELECT id,customer_id,created_at,status FROM orders ORDER BY id"
                ),
            ),
        ],
        [
            "line_items",
            *map(
                list,
                db.execute(
                    "SELECT id,order_id,quantity,unit_price_cents FROM line_items ORDER BY id"
                ),
            ),
        ],
    ]
    encoded = json.dumps(projection, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return sha256(encoded), {table[0]: len(table) - 1 for table in projection}


def generate(path, name, size, seed):
    rng = random.Random(seed)
    ids = sorted(rng.sample(range(1, size * 12), size))
    orders, items = [], []
    for i, order_id in enumerate(ids):
        count = rng.randint(1, 6)
        if i % 11 == 0:
            count = 0
        elif name == "skewed" and i % 199 == 1:
            count = rng.randint(64, 112)
        subtotal = 0
        for _ in range(count):
            quantity, price = rng.randint(1, 8), rng.randint(0, 15000)
            items.append((len(items) + 1, order_id, quantity, price))
            subtotal += quantity * price
        delta = rng.randint(1, max(5, subtotal // 10))
        wrong = (
            subtotal - delta
            if subtotal >= delta and rng.randrange(2)
            else subtotal + delta
        )
        orders.append(
            (
                order_id,
                rng.randint(1, size // 2),
                f"2026-10-{rng.randrange(1, 29):02}T{rng.randrange(24):02}:00:00Z",
                rng.choice(("open", "closed", "on_hold")),
                wrong,
            )
        )
    rng.shuffle(items)
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA)
        db.executemany("INSERT INTO orders VALUES(?,?,?,?,?)", orders)
        db.executemany("INSERT INTO line_items VALUES(?,?,?,?)", items)
        db.commit()
        protected, counts = fingerprint(db)
    return dict(
        id=name,
        file=f"fixtures/{name}.sqlite",
        seed=seed,
        row_counts=counts,
        sha256=sha256(path.read_bytes()),
        protected_sha256=protected,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="new or empty output directory")
    args = parser.parse_args()
    out = args.destination
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("fixture generation requires an empty destination")
    (out / "fixtures").mkdir()
    rows = [
        generate(out / f"fixtures/{name}.sqlite", name, size, seed)
        for name, size, seed in VARIANTS
    ]
    manifest = dict(
        id="order-total-repair",
        version=1,
        sqlite_version=sqlite3.sqlite_version,
        entrypoint="runner.py",
        task="TASK.md",
        contract="CONTRACT.md",
        task_sha256=sha256((ROOT / "TASK.md").read_bytes()),
        contract_sha256=sha256((ROOT / "CONTRACT.md").read_bytes()),
        database="orders.sqlite",
        submission="submission.sql",
        reward="binary_all_three",
        variants=rows,
    )
    manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
    (out / "manifest.json").write_bytes(manifest_bytes)
    (out / "manifest.sha256").write_text(sha256(manifest_bytes) + "\n")


if __name__ == "__main__":
    main()
