"""`portfolio start`: run the engine and the web app together and watch both.

* The engine starts first. The web app starts once the engine's `/health` answers.
* A stop signal (SIGTERM, SIGINT) goes to the engine first. The command waits for it to finish
  (the engine ends a run at its next position, marks it interrupted and discards the snapshot
  being built), and only then stops the web app.
* If either process ends on its own, the command stops the other and exits non-zero.

The two are separate processes: the engine owns the database and the web app never opens it.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import httpx

GRACE_ENGINE = 20.0  # a stop gives the engine this long to end a run and exit
GRACE_UI = 5.0
HEALTH_WAIT = 60.0


@dataclass
class Plan:
    engine: Sequence[str]
    ui: Sequence[str]
    health_url: str
    env: dict[str, str] = field(default_factory=dict)  # for both processes
    ui_env: dict[str, str] = field(default_factory=dict)  # for the web app only


def engine_command(data_dir: str | None, port: int) -> list[str]:
    cmd = [sys.executable, "-m", "portfolio_xray.cli", "engine", "--port", str(port)]
    if data_dir:
        cmd += ["--data-dir", data_dir]
    return cmd


def ui_command(ui_port: int, address: str) -> list[str]:
    return [
        sys.executable, "-m", "portfolio_xray.cli", "ui", "--port", str(ui_port),
        "--address", address,
    ]  # fmt: skip


def health_ok(url: str, timeout: float = 1.0) -> bool:
    try:
        r = httpx.get(
            url, timeout=timeout, headers={"X-Portfolio-Client": "supervisor"}, trust_env=False
        )
        return r.status_code == 200 and bool(r.json().get("ready"))
    except (httpx.HTTPError, ValueError):
        return False


def _spawn_in_own_group(cmd, env=None):
    """Start a process as the leader of its own process group, so a stop reaches everything it
    started (the web app is a launcher with Streamlit beneath it) and not only the launcher."""
    return subprocess.Popen(cmd, env=env, start_new_session=True)  # noqa: S603


def _signal(proc, sig) -> None:
    """Signal the process's whole group. The group id is the process id (it was started as a
    group leader), which stays valid for the group after the leader itself has died."""
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass
    except AttributeError:  # a test double with no pid
        (proc.terminate if sig == signal.SIGTERM else proc.kill)()


class Supervisor:
    def __init__(
        self,
        plan: Plan,
        *,
        spawn: Callable[..., subprocess.Popen] = None,
        healthy: Callable[[str], bool] = health_ok,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        log: Callable[[str], None] = lambda s: print(s, file=sys.stderr, flush=True),
        grace_engine: float = GRACE_ENGINE,
        grace_ui: float = GRACE_UI,
        health_wait: float = HEALTH_WAIT,
    ):
        self.plan, self._healthy = plan, healthy
        self._spawn = spawn or _spawn_in_own_group
        self._sleep, self._clock, self._log = sleep, clock, log
        self.grace_engine, self.grace_ui, self.health_wait = grace_engine, grace_ui, health_wait
        self.engine: subprocess.Popen | None = None
        self.ui: subprocess.Popen | None = None
        self.stop_requested = False
        self.code = 0

    # --- signals ----------------------------------------------------------------------
    def request_stop(self, *_: object) -> None:
        self.stop_requested = True

    def install_signals(self) -> None:
        signal.signal(signal.SIGTERM, self.request_stop)
        signal.signal(signal.SIGINT, self.request_stop)

    # --- the run ----------------------------------------------------------------------
    def run(self) -> int:
        env = {**os.environ, **self.plan.env}
        try:
            self.engine = self._spawn(list(self.plan.engine), env=env)
            if not self._wait_healthy():
                return self._finish(self.code or 1)
            # Task 3.20 takes the data path away from the web app (it will use the API only);
            # until the page is rewritten it still reads the folder, so `plan.ui_env` decides.
            self.ui = self._spawn(list(self.plan.ui), env={**env, **self.plan.ui_env})
            return self._watch()
        finally:
            self._shutdown()

    def _wait_healthy(self) -> bool:
        start = self._clock()
        while self._clock() - start < self.health_wait:
            if self.stop_requested:
                self.code = 0
                return False
            rc = self.engine.poll()
            if rc is not None:
                self._log(f"The engine ended before it was ready (exit code {rc}).")
                self.code = rc or 1
                return False
            if self._healthy(self.plan.health_url):
                return True
            self._sleep(0.1)
        self._log("The engine did not become ready in time.")
        self.code = 1
        return False

    def _watch(self) -> int:
        while True:
            if self.stop_requested:
                return self._finish(0)
            erc = self.engine.poll()
            if erc is not None:
                self._log(f"The engine ended (exit code {erc}); stopping.")
                return self._finish(erc if erc else 1)
            urc = self.ui.poll()
            if urc is not None:
                self._log(f"The web app ended (exit code {urc}); stopping.")
                return self._finish(urc if urc else 1)
            self._sleep(0.2)

    def _finish(self, code: int) -> int:
        self.code = code
        return code

    # --- stopping ---------------------------------------------------------------------
    def _shutdown(self) -> None:
        """Engine first, and wait for it: it ends a run and discards the snapshot being built.
        Only then the web app."""
        self._stop(self.engine, self.grace_engine, "engine")
        self._stop(self.ui, self.grace_ui, "web app")

    def _stop(self, proc: subprocess.Popen | None, grace: float, name: str) -> None:
        if proc is None:
            return
        if proc.poll() is not None:  # the launcher is gone; sweep whatever it left in its group
            if hasattr(proc, "pid"):
                _signal(proc, signal.SIGKILL)
            return
        if hasattr(proc, "pid"):
            _signal(proc, signal.SIGTERM)  # the whole group: a launcher and what it started
        else:
            proc.terminate()
        start = self._clock()
        while proc.poll() is None and self._clock() - start < grace:
            self._sleep(0.05)
        if proc.poll() is None:
            self._log(f"The {name} did not stop in {grace:.0f} s; killing it.")
            if hasattr(proc, "pid"):
                _signal(proc, signal.SIGKILL)
            else:
                proc.kill()
            proc.wait()
