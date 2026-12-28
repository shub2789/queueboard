"""A real loopback HTTP server backed by a disposable database."""
import socket
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from threading import Thread

import uvicorn

from app import create_app


@contextmanager
def serve(workers=2):
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        application = create_app(Path(tmp) / "test.sqlite", workers=workers)
        server = uvicorn.Server(uvicorn.Config(application, log_level="error", ws="none"))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 8
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Test server did not start")
                time.sleep(.02)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=8)
