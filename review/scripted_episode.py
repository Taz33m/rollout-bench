"""Drive a native Prime episode with deterministic local chat completions."""

import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from threading import Thread
from unittest.mock import patch

import verifiers.v1 as vf


def scripted_episode(
    tmp_path,
    name,
    reply,
    *,
    calls=(),
    interactive=False,
    taskset_options=None,
    task_id=None,
    before_reply=None,
):
    requests = []
    paths = []

    class Completion(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            index = len(requests)
            requests.append(body)
            paths.append(self.path)
            if before_reply:
                before_reply(index)
            message = dict(role="assistant", content=reply)
            finish = "stop"
            if index < len(calls):
                name, args = calls[index]
                tool = dict(
                    id=f"call_{index}",
                    type="function",
                    function=dict(name=name, arguments=json.dumps(args)),
                )
                message = dict(role="assistant", content=None, tool_calls=[tool])
                finish = "tool_calls"
            common = dict(id="chatcmpl-control", model="scripted-control", created=1)
            if body.get("stream"):
                if "tool_calls" in message:
                    message["tool_calls"][0]["index"] = 0
                pieces = [
                    dict(index=0, delta=message, finish_reason=None),
                    dict(index=0, delta={}, finish_reason=finish),
                ]
                frames = [
                    json.dumps(
                        dict(**common, object="chat.completion.chunk", choices=[p])
                    )
                    for p in pieces
                ]
                data = "".join(
                    f"data: {frame}\n\n" for frame in [*frames, "[DONE]"]
                ).encode()
                content_type = "text/event-stream"
            else:
                choice = dict(index=0, message=message, finish_reason=finish)
                data = json.dumps(
                    dict(**common, object="chat.completion", choices=[choice])
                ).encode()
                content_type = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    async def run(port):
        taskset = {"id": name, **(taskset_options or {})}
        if interactive:
            taskset["task"] = {"interactive": True}
        config = vf.SingleAgentEnvConfig(
            taskset=taskset,
            agent={"runtime": {"type": "subprocess"}, "max_turns": 1 + len(calls)},
            timeout={"episode": 100},
        )
        env = vf.load_environment(config)
        ctx = vf.ModelContext(
            model="scripted-control",
            client=vf.EvalClientConfig(
                base_url=f"http://127.0.0.1:{port}/v1", api_key_var="RL_LOOPBACK_TOKEN"
            ),
        )
        (task,) = [t for t in env.taskset if task_id is None or t.data.id == task_id]
        async with env.serving():
            return await env.run_episode(task, ctx)

    with (
        patch.dict(
            os.environ,
            {"RL_TRACE_DIR": str(tmp_path), "RL_LOOPBACK_TOKEN": "local-test"},
        ),
        ThreadingHTTPServer(("127.0.0.1", 0), Completion) as server,
    ):
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            episode = asyncio.run(run(server.server_port))
        finally:
            server.shutdown()
            thread.join()
    assert paths == ["/v1/chat/completions"] * (len(calls) + 1)
    assert all(r["model"] == "scripted-control" for r in requests)
    (trace,) = episode.traces
    return episode, trace, requests
