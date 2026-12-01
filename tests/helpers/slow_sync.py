"""A sync child for tests: the real `sync_process`, with a pause after each file's first
position so a test can read progress, start a second sync, or kill it. Offline: provider
answers come from the recorded file. Usage: slow_sync.py DATA_DIR RUN_ID PAUSE_SECONDS"""

import json
import os
import sys
import time
from pathlib import Path

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.background import sync_process

data_dir, run_id, pause = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
RECORDED = json.loads(
    (Path(__file__).parent.parent / "fixtures/yfinance/holdings.json").read_text()
)


from portfolio_xray.http import HttpClient, Recorder  # noqa: E402

# a saved contact turns look-through on: it must still never reach the network in a test
OFFLINE = HttpClient(mode="replay", recorder=Recorder(Path(data_dir) / ".no-recordings"))


class Slow:
    def __init__(self, inner):
        self.inner, self.seen = inner, set()

    def __getattr__(self, name):
        real = getattr(self.inner, name)

        def call(*a, **k):
            out = real(*a, **k)
            if name == "file_counts" and a[0] not in self.seen and a[1] >= 1:
                self.seen.add(a[0])
                marker = Path(data_dir) / f"ready-{len(self.seen)}"
                marker.write_text(a[0])
                marker.chmod(0o600)
                if os.environ.get("STUB_LONG_STEP"):  # a long lookup: a count and an estimate
                    self.inner.stage("VXUS identifiers", 0, 1240)
                    time.sleep(2.2)
                    self.inner.stage("VXUS identifiers", 200, 1240)
                time.sleep(pause)
            return out

        return call


sync_process(
    data_dir, run_id,
    make_ctx=lambda d: cli.make_context(d, FixedSalt("s"), RECORDED.get, http=OFFLINE),
    wrap_sink=Slow,
)  # fmt: skip
