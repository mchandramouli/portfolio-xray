"""The web app makes no outside call at start-up (task 3.30a).

Streamlit, started on 0.0.0.0 and headless as in the container, asks checkip.amazonaws.com for the
machine's public address to print an "External URL" line (`bootstrap._print_url`,
`net_util.get_external_ip`). The test starts the real web app with that function replaced by one
that records the call and returns nothing; the call must not happen and neither address line may
be printed.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import urllib.request

from browser_helpers import free_port, wait_port

SITECUSTOMIZE = """
import os
if os.environ.get("PXR_EXTERNAL_IP_MARK"):
    import streamlit.net_util as n
    def _called():
        open(os.environ["PXR_EXTERNAL_IP_MARK"], "a").write("called\\n")
        return None
    n.get_external_ip = _called
"""


def test_web_app_started_as_in_the_container_asks_nobody_for_the_public_address(tmp_path):
    (tmp_path / "site").mkdir()
    (tmp_path / "site/sitecustomize.py").write_text(SITECUSTOMIZE)
    mark, log, port = tmp_path / "mark", tmp_path / "ui.log", free_port()
    env = {
        **os.environ,
        "PXR_EXTERNAL_IP_MARK": str(mark),
        "PYTHONPATH": str(tmp_path / "site"),
        "PORTFOLIO_ENGINE_URL": "http://127.0.0.1:1",  # nothing there; the page is not the test
    }
    with log.open("w") as out:
        proc = subprocess.Popen(  # noqa: S603
            [
                sys.executable,
                "-m",
                "portfolio_xray.cli",
                "ui",
                "--port",
                str(port),
                "--address",
                "0.0.0.0",
            ],  # fmt: skip
            env=env,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            wait_port(port)
            url = f"http://127.0.0.1:{port}/_stcore/health"
            assert urllib.request.urlopen(url, timeout=10).status == 200  # noqa: S310
            time.sleep(1.0)  # the start-up lines are printed around the first request
        finally:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(20)
    text = log.read_text()
    assert not mark.exists(), "the web app asked for the machine's public address"
    assert "External URL" not in text and "Network URL" not in text
