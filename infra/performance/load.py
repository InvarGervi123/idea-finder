"""Run the k6 smoke workload against a disposable loopback dashboard."""

import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from benchmark import fixture
from werkzeug.serving import WSGIRequestHandler, make_server

from idea_finder.operations import production_app

K6_VERSION = "v1.6.0"


class QuietHandler(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


def main():
    version = subprocess.check_output(["k6", "version"], text=True, timeout=5)
    if version.split()[1] != K6_VERSION:
        raise SystemExit(f"k6 {K6_VERSION} is required, found {version.strip()}")

    with TemporaryDirectory(prefix="idea-finder-load-") as directory:
        database = Path(directory) / "load.sqlite3"
        fixture(database, 100)
        os.environ["IDEA_FINDER_DB"] = str(database)
        os.environ["IDEA_FINDER_DB_BACKEND"] = "sqlite"
        server = make_server(
            "127.0.0.1", 0, production_app(), threaded=True, request_handler=QuietHandler
        )
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            return subprocess.run(
                ["k6", "run", "--quiet", str(Path(__file__).with_suffix(".js"))],
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": directory,
                    "XDG_CONFIG_HOME": directory,
                    "LOAD_TARGET": f"http://127.0.0.1:{server.server_port}",
                },
                timeout=35,
                check=False,
            ).returncode
        finally:
            server.shutdown()
            thread.join()
            server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
