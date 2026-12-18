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


def mix_answer(client: EngineClient, mix: dict | None, moved: dict) -> dict:
    """The engine's mix return for these assumptions. One call per change of them (or of the
    mix): the last answers are kept, so the page and a modal showing the same values ask once.
    An EngineError (no mix) is left to the caller."""
    kept = st.session_state.setdefault(MIXRET, {})
    key = (tuple(sorted((mix or {}).items())), tuple(sorted(moved.items())))
    if key not in kept:
        if len(kept) > 40:
            kept.clear()
        kept[key] = client.get("/projection/mix-return", **moved)
    return kept[key]


def render(client: EngineClient) -> None:
    st.header("Retirement plan: Default")
    try:
        info = client.get("/projection")
    except EngineError as e:
        st.error(str(e))  # an unreadable file: the engine's sentence, and no lines
        return
    this_year = date.today().year
    avg, saved = info["averages"], info["plan"]
    if info.get("plan_problem"):
        st.warning(info["plan_problem"])
    if PLAN not in st.session_state:
        st.session_state[PLAN] = fr.form_from_plan(saved, this_year) if saved else fr.blank_plan()
    plan = st.session_state[PLAN]

    st.markdown("- " + fr.start_sentence(info["start_cents"]))
    moved = fr.moved_sliders(plan["sliders"], avg)
    try:
        answer = mix_answer(client, info["mix"], moved)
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

    ready = fr.plan_ready(plan)
    body = fr.projection_body(plan, avg, this_year) if ready else None
    note = None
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
    if ready and ran is not None and body != ran["body"]:
        beside.warning(fr.INPUTS_CHANGED)
    if ready and ran is None and saved:
        beside.info(fr.PRESS_RUN)
    if ran is not None:
        result_panel(ran, this_year)
    fold(info)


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
        card = fr.mix_card(info["mix"], mix_answer(client, info["mix"], moved))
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
        if line := fr.unmapped_line(info["unmapped_cents"], info["start_cents"]):
            st.markdown(line)
        st.markdown("**Left out:**")
        st.markdown("\n".join(f"- {x}" for x in fr.LEFT_OUT))
        st.markdown("**Sources:**")
        st.markdown("\n".join(f"- {x}" for x in fr.CITATIONS))
