"""Start the non-elevated Windows bundle with isolated settings and no browser."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import urllib.request


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    args = parser.parse_args()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    def call(endpoint, data=None):
        url = f"http://127.0.0.1:{port}/" + endpoint
        request = urllib.request.Request(url, headers={"Content-Type": "application/json"},
                                         data=None if data is None else json.dumps(data).encode())
        with urllib.request.urlopen(request, timeout=3) as resp:
            return json.load(resp) if endpoint.startswith("api/") else resp.read()

    with tempfile.TemporaryDirectory() as root:
        process = subprocess.Popen([str(args.exe.resolve()), "--port", str(port), "--no-browser"],
                                   env=dict(os.environ, LOCALAPPDATA=root), cwd=root,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError(f"Premature exit {process.returncode}")
                try:
                    info = call("api/feedback")
                    break
                except OSError:
                    time.sleep(.2)
            else:
                raise TimeoutError("Feedback server did not start")
            assert not info["config"]["enabled"] and len(info["config"]["effects"]) == 15
            for page in ("", "feedback.js", "feedback.css"):
                assert b"feedback" in call(page)
            assert call("api/feedback/save", {"config": {"gain": .27}})["ok"]
            assert call("api/feedback")["config"]["gain"] == .27
            wave = call("api/feedback/wave", {"id": "TreeChop"})
            assert max(wave["left"]) > 0 and max(wave["right"]) > 0
            time.sleep(2)
            state = call("api/feedback/state")
            print({key: state.get(key) for key in ("usb", "format", "pid", "output", "errors", "running")})
            assert state["running"] and not state["capturing"]
            assert call("api/feedback/stop", {})["ok"]
            assert call("api/feedback/state")["paused"]
            assert call("api/feedback/resume", {})["ok"]
        finally:
            if process.poll() is None:
                call("api/shutdown", {})
            assert process.wait(timeout=15) == 0
        print("Feedback smoke OK")


if __name__ == "__main__":
    main()
