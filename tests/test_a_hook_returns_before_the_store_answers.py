"""The Stop hook returns at once, and a detached copy of it makes the write and logs it after the
hook has gone (B-9110): a Stop hook still running when a `claude -p` reply is done makes that run
exit 1.
"""
import http.server
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1] / "hooks"
STORE_DELAY_S = 3.0


class _SlowStore(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        time.sleep(STORE_DELAY_S)
        self.send_response(503)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def store(tmp_path):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SlowStore)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    target = tmp_path / "target.json"
    target.write_text(json.dumps({"active": "t", "targets": {"t": {
        "mcp_url": "http://127.0.0.1:%d/mcp" % server.server_port, "mcp_bearer": "test"}}}))
    env = dict(os.environ, MANTLE_TARGET_FILE=str(target), MANTLE_HOOK_LOG=str(tmp_path / "hook.log"))
    env.pop("MANTLE_HOOK_WORKER", None)
    env.pop("MANTLE_MCP_URL", None)
    yield env, tmp_path / "hook.log"
    server.shutdown()


def _stop(tmp_path):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("\n".join(json.dumps(e) for e in (
        {"type": "user", "message": {"role": "user", "content": "What is the plan?"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "This."}]}},
    )) + "\n")
    return {"hook_event_name": "Stop", "session_id": "s1", "cwd": str(tmp_path),
            "transcript_path": str(transcript)}


def _run(payload, env):
    start = time.monotonic()
    done = subprocess.run([sys.executable, str(HOOKS / "archive_transcript.py")], input=json.dumps(payload).encode(),
                          capture_output=True, env=env, timeout=60)
    return done.returncode, time.monotonic() - start


def test_the_stop_hook_returns_at_once_and_its_copy_logs_the_write(store, tmp_path):
    env, log = store
    rc, took = _run(_stop(tmp_path), env)
    assert rc == 0
    assert took < STORE_DELAY_S, "the hook waited %.1f s on the store" % took
    end = time.monotonic() + STORE_DELAY_S + 20
    while time.monotonic() < end and not log.exists():
        time.sleep(0.2)
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    assert [(e["event"], e["outcome"]) for e in events] == [("archive_transcript", "unconfirmed")], \
        "the detached copy logged no write: %s" % events


def test_the_copy_itself_waits_on_the_store(store, tmp_path):
    # The worker does the write in its own process; this is what the hook no longer waits for.
    env, _ = store
    env = dict(env, MANTLE_HOOK_WORKER="1")
    rc, took = _run(_stop(tmp_path), env)
    assert rc == 0
    assert took >= STORE_DELAY_S
