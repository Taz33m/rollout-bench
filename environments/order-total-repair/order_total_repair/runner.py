"""Check frozen public inputs or run one SQL submission with the author's verifier."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys

if __package__:
    from .fixtures import fingerprint, sha256
else:
    from fixtures import fingerprint, sha256
from harness.runner import run_variants
from harness.verifier import Fixture, Outcome, Verdict


# This driver is trusted infrastructure. Only the SQL program runs in the agent container.
DRIVER = """from pathlib import Path
import sqlite3
db = sqlite3.connect('orders.sqlite', isolation_level=None)
try:
    db.executescript(Path('submission.sql').read_text(encoding='utf-8'))
finally:
    db.close()
"""


def load_manifest(path):
    raw_manifest = path.read_bytes()
    if sha256(raw_manifest) != path.with_suffix(".sha256").read_text().strip():
        raise ValueError("manifest hash mismatch")
    manifest = json.loads(raw_manifest)
    if (
        manifest["id"],
        manifest["version"],
        manifest["database"],
        manifest["submission"],
    ) != ("order-total-repair", 1, "orders.sqlite", "submission.sql"):
        raise ValueError("unsupported manifest")
    for document in ("task", "contract"):
        payload = (path.parent / manifest[document]).read_bytes()
        if sha256(payload) != manifest[document + "_sha256"]:
            raise ValueError(f"{document} hash mismatch")
    return manifest


def load_inputs(path, program):
    manifest = load_manifest(path)
    sizes = [200, 800, 2000]
    if len(manifest["variants"]) != len(sizes):
        raise ValueError("expected three variants")
    cases = []
    for desc, size in zip(manifest["variants"], sizes, strict=True):
        source = (path.parent / desc["file"]).read_bytes()
        if sha256(source) != desc["sha256"]:
            raise ValueError(f"{desc['id']}: public database hash mismatch")
        # Work solely on known, hash-checked pre-rollout bytes. This module
        # does not interpret or evaluate an agent's submitted database.
        db = sqlite3.connect(":memory:")
        try:
            db.deserialize(source)
            protected, counts = fingerprint(db)
        finally:
            db.close()
        if (
            counts != desc["row_counts"]
            or counts["orders"] != size
            or protected != desc["protected_sha256"]
        ):
            raise ValueError(f"{desc['id']}: protected baseline mismatch")
        metadata = dict(
            input_sha256=desc["sha256"],
            protected_sha256=protected,
            row_counts=counts,
            submission_sha256=sha256(program),
        )
        cases.append(
            Fixture(
                desc["id"],
                {"orders.sqlite": source, "submission.sql": program},
                metadata,
            )
        )
    if len({f.id for f in cases}) != len(sizes):
        raise ValueError("duplicate variant IDs")
    return cases


def verifier_path(path=None):
    if path is not None:
        return Path(path)
    return Path(
        os.environ.get(
            "ORDER_TOTAL_VERIFIER", Path(__file__).with_name("author_verifier.py")
        )
    )


def load_author_verifier(path=None):
    """Hash and execute the same trusted source bytes, including after fast edits."""
    path = verifier_path(path).resolve()
    source = path.read_bytes()
    digest = sha256(source)
    spec = importlib.util.spec_from_file_location(
        f"orders_author_verifier_{digest}", path
    )
    if path.suffix != ".py" or spec is None or spec.loader is None:
        raise ValueError("expected a trusted Python verifier file")
    code = compile(source, str(path), "exec", dont_inherit=True)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    # The default loader may reuse bytecode when two edits have the same size
    # and modification time. The evidence hash identifies this source version.
    exec(code, module.__dict__)
    if not callable(getattr(module, "verify", None)):
        raise TypeError("trusted verifier must export a callable verify")
    return module.verify, digest


def author_verifier(path=None):
    return load_author_verifier(path)[0]


def run_submission(cases, verify, trace_dir):
    def check_binary(fixture, state):
        decision = verify(fixture, state)
        if (
            not isinstance(decision, Verdict)
            or type(decision.solved) is not bool
            or decision.reward != float(decision.solved)
        ):
            raise ValueError("SQL v1 requires a binary verdict")
        return decision

    return run_variants(
        cases[0],
        cases[1:],
        ["python", "-I", "-S", "-c", DRIVER],
        verifier=check_binary,
        trace_dir=trace_dir,
    )


def unscored(outcome, exc):
    print(
        json.dumps(
            dict(outcome=outcome.value, reward=None, variants=[], detail=str(exc))
        )
    )
    return 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, default=Path(__file__).with_name("manifest.json")
    )
    parser.add_argument("--sql", type=Path)
    parser.add_argument(
        "--verifier",
        type=Path,
        help="trusted host module exporting verify(fixture, state)",
    )
    parser.add_argument(
        "--trace-dir", type=Path, default=Path("traces/order-total-repair")
    )
    args = parser.parse_args()
    if args.verifier and not args.sql:
        parser.error("--verifier requires a SQL submission")
    try:
        program = args.sql.read_bytes() if args.sql else b""
    except OSError as exc:
        parser.error(str(exc))
    try:
        cases = load_inputs(args.manifest, program)
    except Exception as exc:
        return unscored(Outcome.INFRA, exc)
    if not args.sql:
        print(
            json.dumps(
                {
                    f.id: {
                        k: v for k, v in f.metadata.items() if k != "submission_sha256"
                    }
                    for f in cases
                },
                indent=2,
            )
        )
        return 0
    try:
        verify, verifier_hash = load_author_verifier(args.verifier)
    except Exception as exc:
        return unscored(Outcome.VERIFIER, exc)
    try:
        results = run_submission(cases, verify, args.trace_dir)
    except OSError as exc:
        return unscored(Outcome.INFRA, exc)
    unavailable = any(r.reward is None for r in results)
    solved = all(r.outcome == Outcome.SOLVED for r in results)
    print(
        json.dumps(
            dict(
                reward=None if unavailable else int(solved),
                verifier_sha256=verifier_hash,
                variants=[
                    dict(
                        id=f.id,
                        outcome=r.outcome.value,
                        reward=r.reward,
                        trace=str(r.trace),
                    )
                    for f, r in zip(cases, results, strict=True)
                ],
            ),
            indent=2,
        )
    )
    return 2 if unavailable else (0 if solved else 1)


if __name__ == "__main__":
    raise SystemExit(main())
