"""Run the browser contract against a temporary loopback-only service."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile
import threading

from waitress import create_server
from webapp import create_app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", required=True)
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as home:
        from socket import socket

        # Allocate the endpoint before constructing the app's origin guard.
        listener = socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        origin = f"http://127.0.0.1:{port}"
        password = "offline-browser-fixture"
        app = create_app(home, password, origin)
        server = create_server(app, sockets=[listener])
        worker = threading.Thread(target=server.run, daemon=True)
        worker.start()
        try:
            subprocess.run([args.node, str(Path(__file__).with_name("test_browser.mjs")),
                            args.browser, origin, password, str(Path(home)/"browser.ok")], check=True, timeout=75,
                           env=os.environ.copy())
            if not (Path(home)/"browser.ok").is_file():
                raise RuntimeError("Browser did not publish its success marker.")
            print((Path(home)/"browser.ok").read_text(encoding="utf-8"))
        finally:
            server.task_dispatcher.shutdown()
            server.close()
            app.extensions["v2c_engine"].close()


if __name__ == "__main__":
    main()
