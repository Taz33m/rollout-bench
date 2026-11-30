"""Tool-boundary checkpoint and lifetime checks using an actual Docker episode."""

import asyncio
import base64
import json
import subprocess

import pytest

from harness.sandbox import Limits
from harness.session import SessionExpired, sandbox_session
from harness.verifier import Fixture


def checked(report):
    assert (
        report["exit_code"] == 0 and not report.get("limit") and not report["timed_out"]
    ), report
    return base64.b64decode(report["output_b64"])


def read_trace(folder, name):
    return [
        json.loads(line) for line in (folder / f"{name}.jsonl").read_text().splitlines()
    ]


def assert_removed(name):
    assert not subprocess.check_output(
        ["docker", "ps", "-aq", "--filter", f"name=^/{name}$"]
    ).strip()


@pytest.mark.determinism
def test_ten_turn_suffix_replays_from_checkpoint(tmp_path):
    async def exercise():
        fixture = Fixture("workdir-replay-17", {"seed": bytes(range(256))})
        async with sandbox_session(fixture, trace_dir=tmp_path) as session:
            ready = checked(
                await session.step(
                    [
                        "sh",
                        "-ec",
                        """
                mkdir -p data/empty
                cp seed data/acc
                chmod 640 data/acc
                ln data/acc alias
                ln -s missing dangling
                mkfifo pipe
                touch -t 202601011212 data/acc
                cat /proc/sys/kernel/hostname
            """,
                    ]
                )
            )
            before = await session.state()
            assert before.files["data/acc"] == bytes(range(256))
            assert before.links == {"dangling": "missing"}
            checkpoint = await session.snapshot()

            async def ten_turns():
                observations = []
                for n in range(10):
                    response = await session.step(
                        [
                            "sh",
                            "-ec",
                            """
                        printf '%s' "$1" >> alias
                        echo "$1" > progress
                        sha256sum data/acc
                        cat /proc/sys/kernel/hostname
                    """,
                            "turn",
                            str(n),
                        ]
                    )
                    output = checked(response)
                    assert output.endswith(ready)
                    observations.append((output, response["state_sha256"]))
                return observations

            first = await ten_turns()
            assert len({digest for _, digest in first}) == 10
            final = await session.state()
            assert final.files["data/acc"] == bytes(range(256)) + b"0123456789"
            await session.restore(checkpoint)
            assert await session.state() == before
            checked(
                await session.step(
                    [
                        "sh",
                        "-ec",
                        """
                test data/acc -ef alias && test -p pipe && test -d data/empty
                test -L dangling && test ! -e progress
                test "$(stat -c %a data/acc)" = 640
                test "$(date -u -r data/acc '+%Y%m%d%H%M')" = 202601011212
            """,
                    ]
                )
            )
            assert await ten_turns() == first
            assert await session.state() == final
            assert 0 < session.cold_start_seconds < 90
        return session.name

    name = asyncio.run(exercise())
    events = read_trace(tmp_path, name)
    assert events[-1]["event"] == "sandbox_closed"
    saved, restored = [e for e in events if e["event"] in ("snapshot", "restore")]
    assert saved["state_sha256"] == restored["state_sha256"]
    assert len([e for e in events if e["event"] == "tool_result"]) == 22
    assert_removed(name)


def test_checkpoint_replacement_and_caller_error_cleanup(tmp_path):
    async def exercise():
        async with sandbox_session(
            Fixture("replacement", {}), trace_dir=tmp_path
        ) as session:
            first = await session.snapshot()
            checked(await session.step(["touch", "added"]))
            second = await session.snapshot()
            with pytest.raises(ValueError, match="current checkpoint"):
                await session.restore(first)
            checked(await session.step(["rm", "added"]))
            await session.restore(second)
            assert (await session.state()).files == {"added": b""}
            raise LookupError("caller stopped")

    with pytest.raises(LookupError, match="caller stopped"):
        asyncio.run(exercise())
    (trace,) = tmp_path.glob("*.jsonl")
    assert read_trace(tmp_path, trace.stem)[-1]["event"] == "sandbox_closed"
    assert_removed(trace.stem)


def test_tool_timeout_ends_session_before_partial_state_can_be_scored(tmp_path):
    async def exercise():
        async with sandbox_session(
            Fixture("bounded", {}), limits=Limits(wall_seconds=0.25), trace_dir=tmp_path
        ) as session:
            result = await session.step(["sh", "-ec", "touch partial; sleep 10"])
            assert result["timed_out"] and "state_sha256" not in result
            with pytest.raises(RuntimeError, match="ended"):
                await session.state()
        return session.name

    assert_removed(asyncio.run(exercise()))


def test_episode_lifetime_bounds_idle_container(tmp_path):
    async def exercise():
        async with sandbox_session(
            Fixture("idle", {}), trace_dir=tmp_path, lifetime_seconds=1
        ) as session:
            # Wait for authoritative process exit before probing the final receipt.
            assert await asyncio.wait_for(session.proc.wait(), 10) == 0
            with pytest.raises(SessionExpired):
                await session.state()
        return session.name

    name = asyncio.run(exercise())
    assert any(e["event"] == "session_expired" for e in read_trace(tmp_path, name))
    assert_removed(name)


def test_cancelled_tool_removes_live_container(tmp_path):
    async def exercise():
        started = asyncio.Event()

        async def run():
            async with sandbox_session(
                Fixture("cancel", {}), trace_dir=tmp_path
            ) as session:
                started.set()
                await session.step(["sleep", "20"])

        task = asyncio.create_task(run())
        await asyncio.wait_for(started.wait(), 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 10)

    asyncio.run(exercise())
    (trace,) = tmp_path.glob("*.jsonl")
    events = [row["event"] for row in read_trace(tmp_path, trace.stem)]
    assert "tool_call" in events and "operation_cancelled" in events
    assert events[-1] == "sandbox_closed"
    assert_removed(trace.stem)


def test_missing_session_image_records_infrastructure_failure(tmp_path):
    async def exercise():
        async with sandbox_session(
            Fixture("missing", {}),
            image="rl-session-missing:absent",
            trace_dir=tmp_path,
        ):
            pytest.fail("missing image unexpectedly launched")

    with pytest.raises((RuntimeError, asyncio.IncompleteReadError)):
        asyncio.run(exercise())
    (trace,) = tmp_path.glob("*.jsonl")
    rows = read_trace(tmp_path, trace.stem)
    assert [r["event"] for r in rows] == [
        "rollout_started",
        "infra_error",
        "sandbox_closed",
    ]
    assert "rl-session-missing" in rows[1]["detail"]
    assert "reward" not in rows[1]
    assert_removed(trace.stem)
