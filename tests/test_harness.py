import base64
import json
import subprocess

import pytest

from harness.runner import Fixture, Limits, Outcome, Verdict, run_rollout, run_variants
from harness.sandbox import IMAGE


def events(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def control_verdict(_, state):
    ok = "ok" in state.files
    return Verdict(ok, float(ok))


def test_image_has_offline_wheels_and_sqlite():
    command = [
        "docker",
        "run",
        "--pull=never",
        "--rm",
        "--network=none",
        "-e",
        "HOME=/tmp",
        IMAGE,
        "sh",
        "-ec",
        """python -m pip download --no-deps --dest /tmp/offline verifiers==0.4.1 >/dev/null
sqlite3 :memory: 'select 1'
python -c 'import verifiers.v1 as vf; from importlib.metadata import version; assert vf.Task; print(version("verifiers"))'""",
    ]
    result = subprocess.run(
        command, check=True, capture_output=True, text=True, timeout=60
    )
    assert result.stdout.splitlines() == ["1", "0.4.1"]


def test_prime_loads_practice_entrypoint():
    import verifiers.v1 as vf
    from cli_log_triage import LogTriageTaskset

    env = vf.load_environment(vf.SingleAgentEnvConfig(taskset={"id": "cli-log-triage"}))
    assert isinstance(env.taskset, LogTriageTaskset)


def test_fresh_container_per_variant_and_host_verification(tmp_path):
    captured = []

    def inspect(fixture, state):
        captured.append(state.files)
        return Verdict(state.files["copy"] == fixture.files["input"], 1.0)

    fixtures = [Fixture(f"v{i}", {"input": bytes([i])}) for i in range(3)]
    results = run_variants(
        fixtures[0],
        fixtures[1:],
        ["sh", "-ec", "test ! -e copy && cp input copy"],
        trace_dir=tmp_path,
        verifier=inspect,
        infra_retries=0,
    )
    assert all(r.outcome == Outcome.SOLVED for r in results)
    assert [s["copy"] for s in captured] == [bytes([i]) for i in range(3)]
    assert len({r.trace for r in results}) == 3
    with pytest.raises(ValueError):
        run_variants(
            fixtures[0], [fixtures[0], fixtures[2]], ["true"], trace_dir=tmp_path
        )


def test_caps_write_monitor_and_output_truncation(tmp_path):
    script = """
import errno, json, os, pathlib, shutil, socket
root = pathlib.Path('/sys/fs/cgroup')
observed = {k: (root/k).read_text().strip() for k in ('cpu.max','memory.max','pids.max')}
observed.update(uid=os.getuid(),
                disk=shutil.disk_usage('/work').total, status=pathlib.Path('/proc/self/status').read_text())
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    observed['external_route_errno'] = errno.errorcode.get(sock.connect_ex(('192.0.2.1', 9)))
pathlib.Path('observed').write_text(json.dumps(observed))
try:
    pathlib.Path('/tmp/probe').write_bytes(b'x')
except OSError:
    pass
else:
    raise AssertionError('outside write succeeded')
os.write(2, b'x' * 10000)
"""
    captured = []

    def inspect(_, state):
        captured.append(json.loads(state.files["observed"]))
        return Verdict(True, 1.0)

    limits = Limits(cpus=0.5, memory_mib=128, disk_mib=2, pids=32, output_bytes=17)
    result = run_rollout(
        Fixture("caps", {}),
        ["python", "-c", script],
        trace_dir=tmp_path,
        limits=limits,
        verifier=inspect,
        infra_retries=0,
    )
    assert result.outcome == Outcome.SOLVED, result.trace.read_text()
    (machine,) = captured
    quota, period = map(int, machine["cpu.max"].split())
    assert quota / period == 0.5
    assert machine["memory.max"] == str(128 * 1024**2)
    assert machine["pids.max"] == "32"
    assert machine["disk"] == 2 * 1024**2
    assert machine["uid"] == 65534 and machine["external_route_errno"] == "ENETUNREACH"
    assert "CapEff:\t0000000000000000" in machine["status"]
    report = next(row for row in events(result.trace) if row["event"] == "tool_result")
    assert report["exit_code"] == 0 and report["denied_writes"] >= 1
    assert any(
        '"/tmp/probe"' in line and "EROFS" in line for line in report["denial_samples"]
    )
    assert (
        report["output_bytes"] == 10000
        and base64.b64decode(report["output_b64"]) == b"x" * 17
    )
    assert 0 < report["cold_start_seconds"] < 90


def test_timeout_discards_partial_state_and_removes_container(tmp_path):
    result = run_rollout(
        Fixture("deadline", {}),
        ["sh", "-c", "touch ok && sleep 10"],
        limits=Limits(wall_seconds=0.15),
        trace_dir=tmp_path,
        verifier=control_verdict,
        infra_retries=0,
    )
    assert (result.outcome, result.reward) == (Outcome.FAILED, 0.0), (
        result.trace.read_text()
    )
    assert next(e for e in events(result.trace) if e["event"] == "tool_result")[
        "timed_out"
    ]
    remaining = subprocess.check_output(
        ["docker", "ps", "-aq", "--filter", f"name=^{result.trace.stem}$"]
    )
    assert remaining.strip() == b""


def test_links_and_fifo_retained_as_metadata(tmp_path):
    def inspect(_, state):
        assert state.links == {"link": "/etc/os-release"}
        assert set(state.modes) == {"link", "pipe"}
        assert not state.files
        return Verdict(True, 1.0)

    result = run_rollout(
        Fixture("metadata", {}),
        ["sh", "-ec", "ln -s /etc/os-release link && mkfifo pipe"],
        trace_dir=tmp_path,
        verifier=inspect,
        infra_retries=0,
    )
    assert result.outcome == Outcome.SOLVED, result.trace.read_text()


def test_infra_retried_but_never_scored(tmp_path):
    result = run_rollout(
        Fixture("missing-image", {}),
        ["true"],
        trace_dir=tmp_path,
        image="rl-harness-test-missing:absent",
        verifier=control_verdict,
    )
    traces = list(tmp_path.glob("*.jsonl"))
    assert len(traces) == 2
    assert all(events(t)[-1]["reward"] is None for t in traces)
    assert result.outcome == Outcome.INFRA and result.reward is None


def test_unimplemented_verifier_is_unscored(tmp_path):
    result = run_rollout(Fixture("stub", {}), ["true"], trace_dir=tmp_path)
    assert (result.outcome, result.reward) == (Outcome.VERIFIER, None)
    assert len(list(tmp_path.iterdir())) == 1
