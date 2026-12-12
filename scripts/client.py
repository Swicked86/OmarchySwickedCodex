"""Bounded metadata-only app-server calls through the installed CLI."""
import json
import os
import subprocess
from queue import Empty, Queue
from threading import Thread
from time import monotonic

from common import ROOT


def metadata(calls, timeout=20):
    with subprocess.Popen(
        ["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
        env={**os.environ, "CODEX_HOME": str(ROOT.parent)},
    ) as server:
        replies = Queue()

        def read():
            try:
                for line in server.stdout:
                    replies.put(json.loads(line))
            finally:
                replies.put(None)

        Thread(target=read, daemon=True).start()
        deadline = monotonic() + timeout

        def send(method, identifier=None, params=None):
            msg = {"method": method}
            if params is not None:
                msg["params"] = params
            if identifier is not None:
                msg["id"] = identifier
            server.stdin.write(json.dumps(msg) + "\n")
            server.stdin.flush()
            if identifier is None:
                return
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError("Codex app-server timed out")
                try:
                    reply = replies.get(timeout=remaining)
                except Empty:
                    raise TimeoutError("Codex app-server timed out") from None
                if reply is None:
                    raise RuntimeError("Codex app-server closed")
                if reply.get("id") == identifier:
                    if "result" not in reply:
                        raise RuntimeError(f"Codex rejected {method}")
                    return reply["result"]

        try:
            send("initialize", 0, {"clientInfo": {"name": "adaptive-model-router", "version": "1.1"}})
            send("initialized")
            return [send(method, index, params) for index, (method, params) in enumerate(calls, 1)]
        finally:
            if server.poll() is None:
                server.kill()
