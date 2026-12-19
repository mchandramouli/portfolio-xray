"""The Projection view (task 4.4): the plan as a list of sentences, each changed in a modal, and
one "Run plan" button. Nothing runs when the view opens or a modal saves; Run plan makes exactly
one POST /projection/run. Nothing is drawn in the sidebar. The sentences, the body, the headline,
the table and the chart are made in frames.py."""

from __future__ import annotations

from datetime import date

import streamlit as st

from portfolio_xray.engine.client import EngineClient, EngineError
from portfolio_xray.ui import frames as fr

TABLE_HEIGHT = 420  # pixels: about eleven rows, then it scrolls inside itself
PLAN = "proj_plan"  # the plan on the page (a form dict); changed only by a modal's Save
RAN = "proj_ran"  # {"body": the body last run, "result": the engine's answer}
OPEN_N = "proj_open_n"  # raised each time a modal opens, so its boxes start from the plan again
MIXRET = "proj_mixret"  # {what was asked: the engine's reply}, the last few
FLASH_N = "proj_mix_n"
NOTE = "proj_note"  # a sentence for the next draw: an Open whose run was refused
START_NOW = "proj_start_now"  # the engine's answer for the plan's filter, as drawn on line 1
GOOD, BAD = ":green", ":red"  # Streamlit's own text colours, made for each theme
PERSON_KEYS = ("age", "retire", "to", "ss", "ssage")


def number(col, label, key, lo, hi, start, step):
    """A number box that starts at `start` the first time and then at what it held. With a value
    already in the session the starting value is left out (a widget given both warns)."""
    return col.number_input(
        label, lo, hi, None if key in st.session_state else start, step, key=key
    )


def keep(keys: list[str]) -> None:
    """Streamlit drops a widget's value in a run that does not draw it (the spouse's boxes while
    the tick is off, the other withdrawal kind's box). Writing the value back to its own key at
    the top of the run keeps it, so it is there when the widget is drawn again."""
    for k in keys:
        if k in st.session_state:
            st.session_state[k] = st.session_state[k]


def mix_answer(
    client: EngineClient, mix: dict | None, moved: dict, name: str | None = None
) -> dict:
    """The engine's mix return for these assumptions. One call per change of them (or of the
    mix): the last answers are kept, so the page and a modal showing the same values ask once.
    An EngineError (no mix) is left to the caller."""
    kept = st.session_state.setdefault(MIXRET, {})
    key = (tuple(sorted((mix or {}).items())), tuple(sorted(moved.items())), name)
    if key not in kept:
        if len(kept) > 40:
            kept.clear()
        kept[key] = client.get("/projection/mix-return", filter=name, **moved)
    return kept[key]


def plan_status(plan: dict, plans: list[dict], avg: dict, this_year: int) -> tuple:
    """(name, changed): the saved plan the page's plan was opened from or saved as, and whether
    the page's plan differs from it (compared as bodies, `from_plan` apart). A `from_plan` that
    names no saved plan is no name."""
    named = {p["name"]: p["plan"] for p in plans}
    name = plan.get("from_plan")
    if name not in named:
        return None, False
    if not fr.plan_ready(plan):
        return name, True
    then = fr.plan_content(fr.form_from_plan(named[name], this_year), avg, this_year)
    return name, fr.plan_content(plan, avg, this_year) != then


def render(client: EngineClient) -> None:
    try:
        info = client.get("/projection")
    except EngineError as e:
        st.header(fr.plan_heading(None, False))
        st.error(str(e))  # an unreadable file: the engine's sentence, and no lines
        return
    this_year = date.today().year
    avg, saved, plans = info["averages"], info["plan"], info.get("plans") or []
    if PLAN not in st.session_state:
        st.session_state[PLAN] = fr.form_from_plan(saved, this_year) if saved else fr.blank_plan()
    plan = st.session_state[PLAN]
    name, changed = plan_status(plan, plans, avg, this_year)
    title, link = st.columns([8, 1], vertical_alignment="center")
    title.header(fr.plan_heading(name, changed))
    open_plans = bool(plans) and link.button("Change", key="proj_c_plan", type="tertiary")
    if info.get("plan_problem"):
        st.warning(info["plan_problem"])
    if info.get("plans_left_out"):
        st.warning(fr.PLANS_LEFT_OUT)
    if open_plans:
        open_modal(plans_modal, client, info, name, changed)

    try:
        names = [f["name"] for f in client.get("/saved-filters")]
    except EngineError:
        names = []
    all_open = info  # GET /projection: every open account
    gone = None
    if plan.get("filter"):  # the plan's saved filter: its balance, mix and counts
        try:
            start = client.get("/projection/start", filter=plan["filter"])
            st.session_state[START_NOW] = {plan["filter"]: start}  # the modal opens on it
            info = {**info, **{k: start[k] for k in ("start_cents", "mix", "unmapped_cents")}}
            line1 = fr.start_sentence(
                start["start_cents"], plan["filter"], (start["accounts"], start["open_accounts"])
            )
        except EngineError as e:
            gone = str(e)
            info = {**info, "start_cents": None, "mix": None, "unmapped_cents": 0}
            line1 = fr.start_refused(gone)
    else:
        line1 = fr.start_sentence(info["start_cents"])
    info = {**info, "filter": None if gone else plan.get("filter")}
    if names or plan.get("filter"):  # a link only when there is something to choose
        if row(line1, "proj_c_start"):
            open_modal(start_modal, client, all_open, names)
    else:
        st.markdown("- " + line1)
    moved = fr.moved_sliders(plan["sliders"], avg)
    if gone:
        line = fr.MIX_DASH
    else:
        try:
            answer = mix_answer(client, info["mix"], moved, info["filter"])
            line = fr.mix_sentence(info["mix"], answer, moved, avg)
        except EngineError as e:
            line = str(e)
    if row(line, "proj_c_mix"):
        open_modal(assumptions_modal, client, info)
    if row(
        fr.people_sentence(plan["people"], this_year), "proj_c_people", plan["people"] is not None
    ):
        open_modal(people_modal)
    if row(fr.savings_sentence(plan["savings"]), "proj_c_savings"):
        open_modal(savings_modal)
    if row(
        fr.withdrawal_sentence(plan["mode"], plan["withdrawal"]),
        "proj_c_w",
        plan["withdrawal"] is not None,
    ):
        open_modal(withdrawal_modal)
    first_age = plan["people"][0]["age"] if plan["people"] else None
    if row(
        fr.stress_sentence(plan["scenario"], info["scenarios"], first_age, this_year),
        "proj_c_stress",
        plan["scenario"] is not None,
    ):
        open_modal(stress_modal, info, this_year)

    ready = fr.plan_ready(plan) and not gone
    shown = {**plan, "from_plan": name}  # a name that is no saved plan is not sent
    body = fr.projection_body(shown, avg, this_year) if ready else None
    note = st.session_state.pop(NOTE, None)
    run, beside = st.columns([2, 6], vertical_alignment="center")
    if run.button("Run plan", type="primary", disabled=not ready, key="proj_run"):
        with st.spinner("Running 10,000 simulated futures…"):
            try:
                result = client.post("/projection/run", body)
                st.session_state[RAN] = {"body": body, "result": result}
            except EngineError as e:
                note = f"Not run: {e}"
    ran = st.session_state.get(RAN)
    if not ready:
        beside.caption(fr.NOT_READY)
    if note:
        beside.error(note)
    if (
        ready
        and ran is not None
        and fr.without_from_plan(body) != fr.without_from_plan(ran["body"])
    ):
        beside.warning(fr.INPUTS_CHANGED)
    if ready and ran is None and saved and not note:
        beside.info(fr.PRESS_RUN)
    save_controls(client, plan, name, changed, ready, avg, this_year)
    if ran is not None:
        result_panel(ran, this_year)
    fold(info)


def save_controls(
    client: EngineClient,
    plan: dict,
    name: str | None,
    changed: bool,
    ready: bool,
    avg: dict,
    this_year: int,
) -> None:
    """Under Run plan: "Save this plan as" for a plan with no name; "Save" and "Save as" for a
    saved plan that was changed; nothing for a saved plan as it is. A save runs nothing and leaves
    the result and "Inputs changed" as they are."""
    if name is not None and not changed:
        return
    note = None

    def save(as_name: str) -> None:
        nonlocal note
        try:
            done = client.post(
                "/projection/plans",
                {"name": as_name, "plan": fr.plan_content(plan, avg, this_year)},
            )
        except EngineError as e:
            note = f"Not saved: {e}"
            return
        plan["from_plan"] = done["saved"]
        st.rerun()

    if name is None:
        a, b = st.columns([3, 1], vertical_alignment="bottom")
        typed = a.text_input("Save this plan as", key="proj_save_name").strip()
        if b.button("Save", key="proj_save", disabled=not ready or not typed):
            save(typed)
    else:
        a, b, c = st.columns([1, 3, 1], vertical_alignment="bottom")
        if a.button("Save", key="proj_save", disabled=not ready):
            save(name)
        typed = b.text_input("Save as", key="proj_save_as_name").strip()
        if c.button("Save as", key="proj_save_as", disabled=not ready or not typed):
            save(typed)
    if note:
        st.error(note)


def row(text: str, key: str, is_set: bool = True) -> bool:
    """One sentence with its link at the right end: "Change", or "Set" while the line is not
    set. True when the link was pressed. The first line has no link and is drawn apart."""
    a, b = st.columns([8, 1], vertical_alignment="center")
    a.markdown("- " + text)
    return b.button("Change" if is_set else "Set", key=key, type="tertiary")


def open_modal(modal, *args) -> None:
    """Open a modal on boxes that start from the plan: new keys each time, so what was typed in
    one that was closed any other way than Save is forgotten."""
    st.session_state[OPEN_N] = st.session_state.get(OPEN_N, 0) + 1
    modal(*args)


# --- the modals ----------------------------------------------------------------------------------
def person_boxes(index: int, start: dict, n: int) -> dict:
    a, b, c = st.columns(3)
    d, e = st.columns(2)
    k = f"pm_{n}_{index}_"
    return {
        "age": number(a, fr.box_name(index, "age"), k + "age", 0, 120, start["age"], 1),
        "retire_year": number(
            b, fr.box_name(index, "retire_year"), k + "retire", 1900, 2200, start["retire_year"], 1
        ),
        "plan_to_age": number(
            c, fr.box_name(index, "plan_to"), k + "to", 1, 130, start["plan_to_age"], 1
        ),
        "ss": number(d, fr.box_name(index, "ss"), k + "ss", 0, 10**9, start["ss"], 1000),
        "ss_age": number(e, fr.box_name(index, "ss_age"), k + "ssage", 62, 70, start["ss_age"], 1),
    }


@st.dialog("You and your spouse", width="large")
def people_modal() -> None:
    n, plan = st.session_state[OPEN_N], st.session_state[PLAN]
    keep([f"pm_{n}_{i}_{k}" for i in (0, 1) for k in PERSON_KEYS] + [f"pm_{n}_spouse"])
    cur = plan["people"] or [dict(fr.NEW_PERSON)]
    people = [person_boxes(0, cur[0], n)]
    if st.checkbox("Include a spouse", value=len(cur) > 1, key=f"pm_{n}_spouse"):
        people.append(person_boxes(1, cur[1] if len(cur) > 1 else dict(fr.NEW_PERSON), n))
    ready = all(p["age"] is not None and p["retire_year"] is not None for p in people)
    if st.button("Save", type="primary", disabled=not ready, key=f"pm_{n}_save"):
        plan["people"] = people
        st.rerun()


@st.dialog("Starting balance")
def start_modal(client: EngineClient, all_open: dict, names: list[str]) -> None:
    """Which accounts the plan starts from: every open account, or a saved filter. The balance
    and the counts follow the choice before Save; a choice the engine refuses shows its sentence
    and Save is off. Saved filters are made on Portfolio."""
    ss = st.session_state
    n, plan = ss[OPEN_N], ss[PLAN]
    options = [fr.ALL_OPEN, *names]
    now = plan.get("filter") if plan.get("filter") in names else fr.ALL_OPEN
    choice = st.selectbox(
        "Accounts included", options, index=options.index(now), key=f"stm_{n}_pick"
    )
    name = None if choice == fr.ALL_OPEN else choice
    refused = None
    try:
        if name is None:
            every = fr.fmt_money(all_open["start_cents"])
            shown = f"Starting balance **{every}** · every open account"
        else:
            kept = ss.setdefault(f"stm_{n}_answers", dict(ss.get(START_NOW) or {}))
            if name not in kept:
                kept[name] = client.get("/projection/start", filter=name)
            shown = fr.start_choice_text(kept[name])
        st.markdown(shown)
    except EngineError as e:
        refused = str(e)
        st.error(refused)
    st.caption(fr.START_CAPTION)
    if st.button("Save", type="primary", disabled=refused is not None, key=f"stm_{n}_save"):
        plan["filter"] = name
        st.rerun()


@st.dialog("Savings until retirement")
def savings_modal() -> None:
    n, plan = st.session_state[OPEN_N], st.session_state[PLAN]
    value = number(
        st, "Inflation-adjusted annual savings until retirement", f"sm_{n}", 0, 10**9,
        plan["savings"], 1000,
    )  # fmt: skip
    if st.button("Save", type="primary", disabled=value is None, key=f"sm_{n}_save"):
        plan["savings"] = value
        st.rerun()


@st.dialog("Withdrawal in retirement")
def withdrawal_modal() -> None:
    n, plan = st.session_state[OPEN_N], st.session_state[PLAN]
    keep([f"wm_{n}_dollars", f"wm_{n}_percent"])
    mode = st.radio(
        "Withdrawal", ["Dollars a year", "Percent of the balance at retirement"],
        index=0 if plan["mode"] == "dollars" else 1, horizontal=True, key=f"wm_{n}_mode",
    )  # fmt: skip
    dollars = mode == "Dollars a year"
    was = plan["withdrawal"] if (plan["mode"] == "dollars") == dollars else None
    if dollars:
        value = number(st, "Before tax, today's $", f"wm_{n}_dollars", 0, 10**9, was, 1000)
    else:
        value = number(st, "Percent", f"wm_{n}_percent", 0.0, 100.0,
                       None if was is None else float(was), 0.25)  # fmt: skip
    if st.button("Save", type="primary", disabled=value is None, key=f"wm_{n}_save"):
        plan["mode"], plan["withdrawal"] = ("dollars" if dollars else "percent"), value
        st.rerun()


@st.dialog("Return and inflation assumptions", width="large")
def assumptions_modal(client: EngineClient, info: dict) -> None:
    """The four assumptions as number boxes, with the mix's return above them following the
    boxes before Save. An emptied box, or a value outside the range, goes back to the value in
    use; "Reset to history" puts the four boxes at history inside the modal."""
    ss = st.session_state
    n, plan, avg = ss[OPEN_N], ss[PLAN], info["averages"]
    top = st.container()  # filled after the boxes are read
    keys = {k: f"am_{n}_{k}" for k in fr.SLIDER_KEYS}

    def taken(key: str) -> None:
        ss[key] = ss[key + "_use"] = fr.taken_value(ss[key], ss[key + "_use"])

    def reset() -> None:
        for k, key in keys.items():
            ss[key] = ss[key + "_use"] = fr.slider_home(avg, k)

    values = {}
    cells = [c for pair in (st.columns(2), st.columns(2)) for c in pair]  # two boxes to a row
    for cell, (k, key) in zip(cells, keys.items(), strict=True):
        if key not in ss:
            ss[key] = ss[key + "_use"] = float(plan["sliders"].get(k, fr.slider_home(avg, k)))
        with cell:
            st.number_input(fr.slider_label(k), value=None, step=0.1, format="%.2f", key=key,
                            on_change=taken, args=(key,))  # fmt: skip
            st.caption(fr.history_line(avg[k], info["history_years"]))
        values[k] = ss[key + "_use"]
    moved = fr.moved_sliders(values, avg)
    try:
        card = fr.mix_card(
            info["mix"], mix_answer(client, info["mix"], moved, info.get("filter")),
            values["inflation"],
        )  # fmt: skip
    except EngineError:
        card = None
    if card:
        flash_n, flash = fr.flash_step(ss.get(f"am_{n}_last"), ss.get(FLASH_N, 0), card["figure"])
        ss[f"am_{n}_last"], ss[FLASH_N] = card["figure"], flash_n
        with top:
            st.caption("Your mix: compounded yearly return")
            st.markdown(fr.figure_html(card["figure"], flash_n, flash), unsafe_allow_html=True)
            if card["diff"]:
                st.markdown(f"{GOOD if card['up'] else BAD}[{card['diff']}]")
            st.caption(card["line"])
    a, b = st.columns(2)
    if a.button("Save", type="primary", key=f"am_{n}_save"):
        plan["sliders"] = moved
        st.rerun()
    b.button("Reset to history", key=f"am_{n}_reset", on_click=reset)


@st.dialog("Saved plans")
def plans_modal(client: EngineClient, info: dict, name: str | None, changed: bool) -> None:
    """Open one of the saved plans (and run it at once), or delete one. Opening a plan that
    would lose what is on the page needs the tick "Open anyway"."""
    ss = st.session_state
    n, plan, this_year = ss[OPEN_N], ss[PLAN], date.today().year
    names = [p["name"] for p in info["plans"]]
    pick = st.selectbox(
        "Saved plans", names, index=names.index(name) if name in names else 0,
        key=f"pl_{n}_pick",
    )  # fmt: skip
    lost = fr.would_lose(name, changed, fr.plan_ready(plan))
    sure = True
    if lost:
        st.markdown(lost)
        sure = st.checkbox("Open anyway", key=f"pl_{n}_anyway")
    if st.button("Open", type="primary", disabled=not sure, key=f"pl_{n}_open"):
        stored = next(p["plan"] for p in info["plans"] if p["name"] == pick)
        form = fr.form_from_plan({**stored, "from_plan": pick}, this_year)
        ss[PLAN] = form
        body = fr.projection_body(form, info["averages"], this_year)
        ss.pop(RAN, None)  # the earlier result belonged to another plan
        try:
            with st.spinner("Running 10,000 simulated futures…"):
                ss[RAN] = {"body": body, "result": client.post("/projection/run", body)}
        except EngineError as e:
            ss[NOTE] = f"Not run: {e}"
        st.rerun()
    st.divider()
    d1, d2 = st.columns([3, 2], vertical_alignment="center")
    ok = d1.checkbox(f"Yes, delete {fr.md_text(pick)}", key=f"pl_{n}_ok")
    if d2.button("Delete plan", key=f"pl_{n}_delete", disabled=not ok):
        try:
            client.delete_plan(pick)
        except EngineError as e:
            st.error(str(e))
        else:
            st.rerun()  # the page keeps its plan; its heading reads Default if this was its name


@st.dialog("Stress test")
def stress_modal(info: dict, this_year: int) -> None:
    """None, or one of five stretches of real years placed at an age (the first person's)."""
    ss = st.session_state
    n, plan, stretches = ss[OPEN_N], ss[PLAN], info["scenarios"]
    labels = {x["key"]: fr.stretch_option(x) for x in stretches}
    options = ["None", *labels.values()]
    now = plan["scenario"]["key"] if plan["scenario"] else None
    pick = st.selectbox(
        "Stress test", options, index=options.index(labels[now]) if now in labels else 0,
        key=f"sx_{n}_pick",
    )  # fmt: skip
    chosen = next((x for x in stretches if labels[x["key"]] == pick), None)
    age = None
    if chosen:
        st.caption(fr.stretch_caption(chosen))
        st.caption(fr.STRESS_NOTE)
        span = fr.stress_start_age(plan, this_year)
        key = f"sx_{n}_age"
        if span is None:
            st.number_input("Starting at your age", value=None, disabled=True, key=key)
            st.caption(fr.STRESS_NEEDS_AGE)
        else:
            home, lo, hi = span
            if key not in ss:
                ss[key] = ss[key + "_use"] = home

            def taken() -> None:
                ss[key] = ss[key + "_use"] = fr.taken_age(ss[key], ss[key + "_use"], lo, hi)

            st.number_input("Starting at your age", value=None, step=1, format="%d", key=key,
                            on_change=taken)  # fmt: skip
            age = ss[key + "_use"]
    if st.button(
        "Save", type="primary", key=f"sx_{n}_save", disabled=chosen is not None and age is None
    ):
        plan["scenario"] = {"key": chosen["key"], "age": int(age)} if chosen else None
        st.rerun()


# --- the result ----------------------------------------------------------------------------------
def result_panel(ran: dict, this_year: int) -> None:
    body, result = ran["body"], ran["result"]
    st.subheader(fr.projection_headline(result, body))
    unit = st.segmented_control(
        "Show in", ["Today's dollars", "Nominal dollars"], default="Today's dollars",
        key="proj_unit",
    ) or "Today's dollars"  # fmt: skip
    today = unit.startswith("Today")
    st.plotly_chart(fr.projection_figure(result, body, this_year, today), key="proj_fan")
    st.dataframe(
        fr.projection_table(result, body, today), hide_index=True, width="stretch",
        height=TABLE_HEIGHT,
    )  # fmt: skip


def fold(info: dict) -> None:
    with st.expander("What this projection assumes", expanded=False):
        if info["mix"]:
            st.markdown(f"**Mix in use:** {fr.mix_line(info['mix'])}.")
        if info["start_cents"] and (
            line := fr.unmapped_line(info["unmapped_cents"], info["start_cents"])
        ):
            st.markdown(line)
        st.markdown("**Left out:**")
        st.markdown("\n".join(f"- {x}" for x in fr.LEFT_OUT))
        st.markdown("**Sources:**")
        st.markdown("\n".join(f"- {x}" for x in fr.CITATIONS))
