"""Run the FitPredict API and dashboard together on localhost."""

import os
from contextlib import ExitStack
from tempfile import TemporaryDirectory
from threading import Thread

from streamlit.web import cli
from werkzeug.serving import make_server

from iaces.api.app import create_app
from iaces.config import PROJECT_ROOT


def main() -> None:
    with ExitStack() as cleanup:
        if os.getenv("IACES_ACCOUNT_DATABASE", "").strip() and not os.getenv("IACES_HOSTED_SESSION_DIR", "").strip():
            directory = cleanup.enter_context(TemporaryDirectory(prefix="iaces-hosted-"))
            os.environ["IACES_HOSTED_SESSION_DIR"] = directory
            cleanup.callback(os.environ.pop, "IACES_HOSTED_SESSION_DIR", None)

        host = "127.0.0.1"
        api_server = make_server(host, 0, create_app(), threaded=True)
        # Port 0 lets each server bind an available port without a separate preflight check.
        api_url = f"http://{host}:{api_server.server_port}"
        os.environ["FITPREDICT_API_URL"] = api_url

        worker = Thread(target=api_server.serve_forever, name="fitpredict-api", daemon=True)
        worker.start()
        try:
            print(f"FitPredict API running at {api_url}", flush=True)
            cli.main(
                args=[
                    "run",
                    str(PROJECT_ROOT / "frontend" / "streamlit_app.py"),
                    f"--server.address={host}",
                    "--server.port=0",
                ],
                prog_name="streamlit",
            )
        finally:
            api_server.shutdown()
            api_server.server_close()
            worker.join()


if __name__ == "__main__":
    main()
