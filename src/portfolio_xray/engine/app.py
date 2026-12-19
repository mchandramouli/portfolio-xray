"""The engine's HTTP API (FastAPI).

`create_app(make_ctx)` takes a function that builds the context once the database is open, so
tests inject an offline one. Nothing here returns a clear account number, the SEC contact or a
key; errors are plain sentences with no values in them.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ..paths import DataPaths
from .core import Engine, NotReady
from .models import (
    AccountName,
    AccountType,
    ClassifyBody,
    CloseBody,
    ContactBody,
    FileName,
    FilterBody,
    ImportBody,
    KeyBody,
    PlanBody,
    PlanSaveBody,
    PurgeBody,
)
from .writes import ActionError

CLIENT_HEADER = "X-Portfolio-Client"
log = logging.getLogger("portfolio_xray.engine")


class ApiError(Exception):
    """A refusal with a plain sentence for the user and an HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message, self.status = message, status


def _allowed_hosts(host: str, port: int | None) -> set[str]:
    hosts = {"127.0.0.1", "localhost", "[::1]"}
    names = set(hosts)
    if port is not None:
        names |= {f"{h}:{port}" for h in hosts}
    names.add(host)
    return names


def create_app(
    paths: DataPaths,
    make_ctx: Callable[..., Any] | None = None,
    *,
    port: int | None = None,
    engine: Engine | None = None,
) -> FastAPI:
    eng = engine or Engine(paths, make_ctx)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not eng.ready:  # the server has usually started it already, after taking the port
            eng.start()
        try:
            yield
        finally:
            eng.stop()

    app = FastAPI(title="Portfolio X-Ray engine", lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)  # fmt: skip
    app.state.engine = eng
    app.state.allowed = _allowed_hosts("", port)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # A page open in the browser cannot set this header on a cross-site request, and a
        # rebinding attack arrives with another Host: both are refused before anything runs.
        host = request.headers.get("host", "")
        allowed = app.state.allowed
        host_ok = host in allowed or host.split(":")[0] in ("127.0.0.1", "localhost", "[::1]")
        if not request.headers.get(CLIENT_HEADER) or not host_ok:
            return JSONResponse({"error": "This request is not allowed."}, status_code=403)
        return await call_next(request)

    @app.exception_handler(ApiError)
    async def api_error(_: Request, e: ApiError):
        return JSONResponse({"error": e.message}, status_code=e.status)

    @app.exception_handler(ActionError)
    async def action_error(_: Request, e: ActionError):
        return JSONResponse({"error": str(e)}, status_code=getattr(e, "status", 400))

    @app.exception_handler(RequestValidationError)
    async def bad_body(_: Request, e: RequestValidationError):
        # never echo the input: a plan holds ages and amounts
        return JSONResponse({"error": "That request was not understood."}, status_code=422)

    @app.exception_handler(NotReady)
    async def not_ready(_: Request, e: NotReady):
        return JSONResponse(
            {"error": "The engine is starting. Try again in a moment."}, status_code=503
        )

    @app.exception_handler(Exception)
    async def unexpected(_: Request, e: Exception):
        log.error("unexpected error: %s", type(e).__name__)  # the type only; never a value
        return JSONResponse({"error": "Something went wrong. Try again."}, status_code=500)

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "ready": eng.ready}

    @app.get("/state")
    def state() -> dict:
        return eng.state()

    # --- reads ------------------------------------------------------------------------
    from datetime import date

    from . import queries as q

    @app.get("/inbox")
    def inbox() -> list[dict]:
        return eng.inbox()

    @app.get("/exposures")
    def exposures(
        account: Annotated[list[str] | None, Query()] = None,
        account_type: Annotated[list[str] | None, Query()] = None,
        institution: Annotated[list[str] | None, Query()] = None,
    ) -> dict:
        f = q.Filters(tuple(account or ()), tuple(account_type or ()), tuple(institution or ()))
        return q.exposures(eng.read(), f)

    @app.get("/filters")
    def filters() -> list[dict]:
        return q.filter_options(eng.read())

    @app.get("/coverage/accounts")
    def coverage_accounts() -> list[dict]:
        return q.accounts_table(eng.read())

    @app.get("/coverage/lookthrough")
    def coverage_lookthrough() -> list[dict]:
        return q.lookthrough_coverage(eng.read())

    @app.get("/coverage/unclassified")
    def coverage_unclassified() -> list[dict]:
        return q.unclassified_reasons(eng.read())

    @app.get("/warnings")
    def warnings() -> list[str]:
        stale, mixed = eng.thresholds()
        out = q.warnings(eng.read(), date.today(), stale, mixed)
        line = q.refresh_line(eng.read())
        return [*out, line] if line else out

    @app.get("/review/counts")
    def review_counts() -> dict:
        return q.review_counts(eng.read())

    @app.get("/accounts")
    def accounts_all() -> list[dict]:
        return q.accounts_all(eng.read())

    @app.get("/review/list")
    def review_list(status: str = "open") -> list[dict]:
        return q.review_list(eng.read(), None if status == "all" else status)

    @app.get("/review/accounts")
    def review_accounts() -> list[dict]:
        return q.accounts_for_editing(eng.read())

    @app.get("/review/files")
    def review_files() -> list[dict]:
        return q.files_needing_a_name(eng.read())

    @app.get("/review/items")
    def review_items() -> list[dict]:
        return q.open_review_items(eng.read())

    @app.get("/unclassified")
    def unclassified() -> list[dict]:
        return q.unclassified_holdings(eng.read())

    # --- writes -----------------------------------------------------------------------
    # The contact and the key are write-only: saved here, never returned, never logged.
    @app.post("/settings/contact")
    def save_contact(body: ContactBody) -> dict:
        eng.writes.save_contact(body.contact)
        return {"contact_set": True}

    @app.post("/settings/openfigi-key")
    def save_key(body: KeyBody) -> dict:
        return {"openfigi_key_set": True, "stored_in": eng.writes.save_key(body.key)}

    @app.delete("/settings/openfigi-key")
    def clear_key() -> dict:
        eng.writes.clear_key()
        return {"openfigi_key_set": False}

    @app.post("/accounts/{account_key}/name")
    def name_account(account_key: str, body: AccountName) -> dict:
        eng.writes.name_account(account_key, body.name)
        return {"ok": True}

    @app.post("/accounts/{account_key}/type")
    def set_type(account_key: str, body: AccountType) -> dict:
        eng.writes.set_account_type(account_key, body.account_type)
        return {"ok": True}

    @app.post("/files/{file_hash}/name")
    def name_file(file_hash: str, body: FileName) -> dict:
        eng.writes.name_waiting_file(file_hash, body.name)
        return {"ok": True}

    @app.post("/snapshots/{snapshot_id}/confirm")
    def confirm(snapshot_id: int) -> dict:
        eng.writes.confirm_held(snapshot_id)
        return {"ok": True}

    @app.post("/snapshots/{snapshot_id}/discard")
    def discard(snapshot_id: int) -> dict:
        eng.writes.discard_held(snapshot_id)
        return {"ok": True}

    @app.post("/review/items/{item_id}/dismiss")
    def dismiss(item_id: int) -> dict:
        return {"ok": True, **eng.writes.dismiss_item(item_id)}

    @app.post("/review/items/{item_id}/resolve")
    def resolve(item_id: int) -> dict:
        return {"ok": True, **eng.writes.resolve_item(item_id)}

    @app.post("/accounts/{account_key}/close")
    def close_account(account_key: str, body: CloseBody) -> dict:
        eng.writes.close_account(account_key, body.on)
        return {"ok": True}

    @app.post("/import")
    def import_file(body: ImportBody) -> dict:
        return eng.writes.import_file(
            body.path, as_of=body.as_of, account_name=body.account_name, force=body.force
        )

    @app.post("/classify")
    def classify(body: ClassifyBody) -> dict:
        return eng.writes.classify(
            body.symbol, body.cusip, body.description,
            proxy=body.proxy, rows=body.rows, status=body.status,
        )  # fmt: skip

    @app.get("/classifications")
    def classifications() -> list[dict]:
        from ..classify.overrides_file import saved_entries
        from ..config import ConfigError

        try:
            entries = saved_entries(eng.paths.overrides_file)
        except ConfigError:
            raise ApiError(
                "The classifications file could not be read. Check config/overrides.yaml.", 400
            ) from None
        return q.saved_classifications(eng.read(), entries)

    @app.delete("/classifications")
    def remove_classification(key: str, value: str) -> dict:
        return eng.writes.remove_classification(key, value)

    @app.get("/saved-filters")
    def saved_filters_list() -> list[dict]:
        """The saved filters that are live; one with nothing left to select is never listed."""
        from .. import saved_filters

        try:
            saved = saved_filters.load(eng.paths.filters_file)
        except saved_filters.FilterError as e:
            raise ApiError(str(e), 400) from None
        options = q.filter_options(eng.read())
        return [f for f in saved if saved_filters.is_live(f, options)]

    @app.post("/saved-filters")
    def saved_filters_save(body: FilterBody) -> dict:
        return eng.writes.save_filter(body)

    @app.delete("/saved-filters/{name}")
    def saved_filters_delete(name: str) -> dict:
        return eng.writes.delete_filter(name)

    # --- retirement projection --------------------------------------------------------
    def _selected(name: str | None) -> q.Filters | None:
        """The accounts a saved filter selects now, or None for every open account. A name with
        no saved filter, or a filter with nothing left, is refused; it is never widened."""
        from .. import saved_filters

        if name is None:
            return None
        gone = ApiError(
            "The saved filter this plan uses is gone. Choose another on the plan's first line.",
            400,
        )
        try:
            wanted = saved_filters.clean_name(name)
            saved = saved_filters.load(eng.paths.filters_file)
        except saved_filters.FilterError:
            raise gone from None
        options = q.filter_options(eng.read())
        flt = next((f for f in saved if f["name"] == wanted), None)
        if flt is None or not saved_filters.is_live(flt, options):
            raise gone
        now = saved_filters.selection(flt, options)
        return q.Filters(
            tuple(now["accounts"]), tuple(now["account_types"]), tuple(now["institutions"])
        )

    def _mix(name: str | None = None):
        from ..projection.mix import MixError, from_totals

        totals = q.class_totals(eng.read(), _selected(name))
        try:
            return from_totals(totals), sum(totals.values())
        except MixError as e:
            return e, sum(totals.values())

    @app.get("/projection")
    def projection_get() -> dict:
        from ..projection import plan as plan_file
        from ..projection import scenarios
        from ..projection.history import shipped
        from ..projection.simulate import averages

        try:
            pf = plan_file.read_file(eng.paths.projection_file)
        except plan_file.PlanError as e:
            raise ApiError(str(e), 400) from None
        saved, problem = pf.working, pf.problem
        mix, total = _mix()
        ok = not isinstance(mix, Exception)
        return {
            "plan": saved.to_dict() if saved else None,
            "plan_problem": problem,
            "scenarios": scenarios.listing(shipped()),
            "plans": [{"name": n, "plan": p.to_dict()} for n, p in pf.named],
            "plans_left_out": pf.left_out,
            "averages": averages(shipped()),
            "start_cents": total,
            "mix": mix.weights() if ok else None,
            "unmapped_cents": mix.unmapped_cents if ok else total,
            "history_years": [shipped().years[0], shipped().years[-1]],
        }

    @app.get("/projection/start")
    def projection_start(filter: str | None = None) -> dict:
        """The starting balance, mix and unmapped amount of every open account, or of the
        accounts a saved filter selects now."""
        chosen = _selected(filter)
        mix, total = _mix(filter)
        if isinstance(mix, Exception):
            raise ApiError(str(mix), 400)
        mine, every = q.count_accounts(eng.read(), chosen)
        return {
            "filter": filter,
            "start_cents": total,
            "mix": mix.weights(),
            "unmapped_cents": mix.unmapped_cents,
            "accounts": mine,
            "open_accounts": every,
        }

    @app.get("/projection/mix-return")
    def projection_mix_return(
        stocks: float | None = None,
        bonds: float | None = None,
        bills: float | None = None,
        inflation: float | None = None,
        filter: str | None = None,
    ) -> dict:
        from ..projection import plan as plan_file
        from ..projection.history import shipped
        from ..projection.simulate import ShiftError, mix_return

        sliders = {
            k: v
            for k, v in (
                ("stocks", stocks),
                ("bonds", bonds),
                ("bills", bills),
                ("inflation", inflation),
            )
            if v is not None
        }
        lo, hi = plan_file.SLIDER_RANGE
        if any(not lo <= v <= hi for v in sliders.values()):  # also refuses nan
            raise ApiError("A slider value is out of range.", 400)
        mix, _ = _mix(filter)
        if isinstance(mix, Exception):
            raise ApiError(str(mix), 400)
        try:
            return mix_return(shipped(), mix, sliders)
        except ShiftError as e:
            raise ApiError(str(e), 400) from None

    @app.post("/projection/run")
    def projection_run(body: PlanBody) -> dict:
        from ..projection import plan as plan_file
        from ..projection.history import shipped
        from ..projection.simulate import ShiftError, report, simulate

        this_year = date.today().year
        try:
            plan = plan_file.from_dict(body.model_dump(), this_year)
        except plan_file.PlanError as e:
            raise ApiError(str(e), 400) from None
        mix, total = _mix(plan.filter)
        if isinstance(mix, Exception):
            raise ApiError(str(mix), 400)
        try:
            result = simulate(shipped(), plan, total / 100.0, mix, this_year=this_year)
        except ShiftError as e:
            raise ApiError(str(e), 400) from None
        eng.writes.save_plan(plan)
        return report(result)

    @app.post("/projection/plans")
    def projection_plans_save(body: PlanSaveBody) -> dict:
        """Save a plan under a name (a plan of that name is replaced) and make it the working
        copy. It is checked as a run checks it; nothing is simulated."""
        from ..projection import plan as plan_file
        from ..projection.history import shipped
        from ..projection.simulate import ShiftError, shifted

        try:
            plan = plan_file.from_dict(body.plan.model_dump(), date.today().year)
            name = plan_file.clean_plan_name(body.name)
        except plan_file.PlanError as e:
            raise ApiError(str(e), 400) from None
        mix, _ = _mix(plan.filter)
        if isinstance(mix, Exception):
            raise ApiError(str(mix), 400)
        try:
            shifted(shipped(), plan.sliders)
        except ShiftError as e:
            raise ApiError(str(e), 400) from None
        eng.writes.save_named_plan(name, plan)
        return {"saved": name}

    @app.delete("/projection/plans/{name}")
    def projection_plans_delete(name: str) -> dict:
        eng.writes.delete_named_plan(name)
        return {"deleted": True}

    @app.post("/backup")
    def backup() -> dict:
        return {"name": eng.writes.backup()}

    @app.post("/rebuild")
    def rebuild() -> dict:
        return eng.writes.rebuild()

    @app.post("/purge")
    def purge(body: PurgeBody) -> dict:
        return eng.writes.purge(body.overrides)

    @app.post("/sync")
    def start_sync() -> dict:
        from ..config import ConfigError

        try:
            res = eng.job.start()
        except ConfigError:
            raise ApiError(
                "The settings file could not be read. Check config/config.yaml in the data folder.",
                400,
            ) from None
        return {"run_id": res.run_id, "started": res.started}

    @app.get("/sync")
    def get_sync() -> dict:
        return eng.job.snapshot()

    return app
