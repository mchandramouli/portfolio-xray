"""The Projection view (task 4.3): the plan's boxes, four market sliders at the left, one
button. Nothing runs when the view opens or a box changes; Run Projection makes exactly one
POST /projection/run. Shaping (the body, the headline, the table, the chart) is in frames.py."""

from __future__ import annotations

from datetime import date

import streamlit as st

from portfolio_xray.engine.client import EngineClient, EngineError
from portfolio_xray.ui import frames as fr

TABLE_HEIGHT = 420  # pixels: about eleven rows, then it scrolls inside itself
RAN = "proj_ran"  # {"body": the body last run, "result": the engine's answer}
BOXES = [f"proj_p{i}_{k}" for i in (0, 1) for k in ("age", "retire", "to", "ss", "ssage")] + [
    "proj_savings", "proj_w_dollars", "proj_w_pct",
]  # fmt: skip


def pair_keys() -> list[str]:
    n = st.session_state.get("proj_slider_n", 0)
    return [f"proj_{w}_{k}_{n}" for k in fr.SLIDER_KEYS for w in ("s", "b")]


def keep_boxes() -> None:
    """Streamlit drops a widget's value in a run that does not draw it (the spouse's boxes while
    the tick is off, the other withdrawal kind's box). Writing the value back to its own key at
    the top of the run keeps it, so it is there when the widget is drawn again."""
    for k in BOXES + pair_keys():
        if k in st.session_state:
            st.session_state[k] = st.session_state[k]


def number(col, label, key, lo, hi, start, step):
    """A number box that starts at `start` the first time and then at what it held. With a value
    already in the session the starting value is left out (a widget given both warns)."""
    return col.number_input(
        label, lo, hi, None if key in st.session_state else start, step, key=key
    )


def render(client: EngineClient) -> None:
    st.header("Projection")
    try:
        info = client.get("/projection")
    except EngineError as e:
        st.error(str(e))  # an unreadable file: the engine's sentence, and no form
        return
    keep_boxes()
    this_year = date.today().year
    avg, years = info["averages"], info["history_years"]
    saved = info["plan"]
    if info.get("plan_problem"):
        st.warning(info["plan_problem"])
    start = saved and fr.form_from_plan(saved, this_year) or fr.blank_form()
    sliders = assumptions(client, avg, years, start["sliders"], info["mix"])
    st.markdown(
        f"Starting balance **{fr.fmt_money(info['start_cents'])}**. "
        "All open accounts, as of your latest statements."
    )
    form = the_form(start, sliders, this_year)
    missing = fr.missing_box(form)
    body = None if missing else fr.projection_body(form, avg, this_year)

    note = None
    if st.button("Run Projection", type="primary", key="proj_run"):
        if missing:
            note = f"Not run: {missing} is empty."
        else:
            with st.spinner("Running 10,000 simulated futures…"):
                try:
                    result = client.post("/projection/run", body)
                    st.session_state[RAN] = {"body": body, "result": result}
                except EngineError as e:
                    note = f"Not run: {e}"
    if note:
        st.error(note)
    ran = st.session_state.get(RAN)
    if ran is None:
        if saved:
            st.info("Press Run Projection to see the result.")
        fold(info)
        return
    if body != ran["body"]:
        st.warning("Inputs changed. Press Run Projection to update.")
    result_panel(ran, this_year)
    fold(info)


MIXRET = "proj_mixret"  # {"key": what was asked, "answer": the engine's reply}
LAST_FIG, FLASH_N = "proj_mix_last", "proj_mix_n"
GOOD, BAD = ":green", ":red"  # Streamlit's own text colours, made for each theme


def mix_answer(client: EngineClient, mix: dict, moved: dict) -> dict | None:
    """The engine's mix return for these slider values. One call per change of the four values
    (or of the mix); a rerun with the same ones asks nothing. None if the engine refuses."""
    key = (tuple(sorted(mix.items())), tuple(sorted(moved.items())))
    kept = st.session_state.get(MIXRET)
    if kept and kept["key"] == key:
        return kept["answer"]
    try:
        answer = client.get("/projection/mix-return", **moved)
    except EngineError:
        return None
    st.session_state[MIXRET] = {"key": key, "answer": answer}
    return answer


def mix_card(client: EngineClient, mix: dict | None, avg: dict, values: dict) -> None:
    """Between two lines, above the sliders: the mix's compounded return, big; its difference
    from history, green or red; the shares and the return after inflation."""
    st.divider()
    answer = mix_answer(client, mix, fr.moved_sliders(values, avg)) if mix else None
    if card := fr.mix_card(mix, answer) if answer else None:
        n, flash = fr.flash_step(
            st.session_state.get(LAST_FIG), st.session_state.get(FLASH_N, 0), card["figure"]
        )
        st.session_state[LAST_FIG], st.session_state[FLASH_N] = card["figure"], n
        st.caption("Your mix: compounded yearly return")
        st.markdown(fr.figure_html(card["figure"], n, flash), unsafe_allow_html=True)
        if card["diff"]:
            st.markdown(f"{GOOD if card['up'] else BAD}[{card['diff']}]")
        st.caption(card["line"])
    st.divider()


def from_slider(s_key: str, b_key: str) -> None:
    """The slider moved: the box shows its value."""
    st.session_state[b_key] = round(st.session_state[s_key], 2)


def from_box(s_key: str, b_key: str) -> None:
    """Something was typed (or a button pressed) in the box: the slider takes it. An emptied box
    or a value outside the slider's range goes back to the value in use, in the box too."""
    value = fr.taken_value(st.session_state[b_key], st.session_state[s_key])
    st.session_state[b_key] = value
    st.session_state[s_key] = value


def pair(k: str, avg: dict, saved: dict, n: int) -> float:
    """One slider and its number box, kept equal, on one line. Both start at the saved value,
    else at the compounded average (a start off the 0.1 grid stays until the slider is moved).
    The box has no bounds or default of its own: with a bound the browser keeps a value outside
    it on screen and sends nothing, and with a default an emptied box reports that default
    instead of nothing. The range is kept in `from_box`."""
    s_key, b_key = f"proj_s_{k}_{n}", f"proj_b_{k}_{n}"
    if s_key not in st.session_state:
        home = fr.slider_home(avg, k)
        st.session_state[s_key] = fr.slider_start(home if n else saved.get(k, home))
    if b_key not in st.session_state:
        st.session_state[b_key] = round(st.session_state[s_key], 2)
    st.markdown(fr.slider_label(k))
    a, b = st.columns([2, 3], vertical_alignment="center")
    value = a.slider(
        f"{fr.box_label(k).split()[0]} slider", fr.SLIDER_MIN, fr.SLIDER_MAX, step=0.1,
        format="%.2f%%", key=s_key, on_change=from_slider, args=(s_key, b_key),
        label_visibility="collapsed",
    )  # fmt: skip
    b.number_input(
        fr.box_label(k), value=None, step=0.1, format="%.2f", key=b_key, on_change=from_box,
        args=(s_key, b_key), label_visibility="collapsed",
    )  # fmt: skip
    return value


def assumptions(
    client: EngineClient, avg: dict, years: list[int], saved: dict, mix: dict | None = None
) -> dict:
    """The mix card, then the four pairs (slider, number box) in the sidebar; "Reset to history"
    puts all four back on new keys."""
    n = st.session_state.get("proj_slider_n", 0)
    values = {}
    with st.sidebar:
        st.header("Assumptions")
        top = st.container()  # drawn last, above the sliders, from their values
        for k in fr.SLIDER_KEYS:
            values[k] = pair(k, avg, saved, n)
            st.caption(fr.history_line(avg[k], years))
        if st.button("Reset to history", key="proj_reset"):
            st.session_state["proj_slider_n"] = n + 1
            st.rerun()
        with top:
            mix_card(client, mix, avg, values)
    return values


def person_boxes(index: int, start: dict | None, this_year: int, who: str) -> dict:
    s = start or {"age": None, "retire_year": None, "plan_to_age": 95, "ss": 0, "ss_age": 67}
    a, b, c, d, e = st.columns(5)
    k = f"proj_p{index}_"
    return {
        "age": number(a, fr.box_name(index, "age"), k + "age", 0, 120, s["age"], 1),
        "retire_year": number(
            b, fr.box_name(index, "retire_year"), k + "retire", 1900, 2200, s["retire_year"], 1
        ),
        "plan_to_age": number(
            c, fr.box_name(index, "plan_to"), k + "to", 1, 130, s["plan_to_age"], 1
        ),
        "ss": number(d, fr.box_name(index, "ss"), k + "ss", 0, 10**9, s["ss"], 1000),
        "ss_age": number(e, fr.box_name(index, "ss_age"), k + "ssage", 62, 70, s["ss_age"], 1),
    }


def the_form(start: dict, sliders: dict, this_year: int) -> dict:
    people = [person_boxes(0, start["people"][0], this_year, "you")]
    if st.checkbox("Include a spouse", value=len(start["people"]) > 1, key="proj_spouse"):
        spouse = start["people"][1] if len(start["people"]) > 1 else None
        people.append(person_boxes(1, spouse, this_year, "your spouse"))
    savings = number(st, "Inflation-adjusted annual savings until retirement", "proj_savings",
                     0, 10**9, start["savings"], 1000)  # fmt: skip
    g, h = st.columns([2, 1])  # the withdrawal: the choice, with its box beside it
    mode = g.radio(
        "Withdrawal", ["Dollars a year", "Percent of the balance at retirement"],
        index=0 if start["mode"] == "dollars" else 1, horizontal=True, key="proj_mode",
    )  # fmt: skip
    dollars = mode == "Dollars a year"
    first = start["withdrawal"] if (start["mode"] == "dollars") == dollars else None
    if dollars:
        w = number(h, "Before tax, today's $", "proj_w_dollars", 0, 10**9, first, 1000)
    else:
        w = number(h, "Percent", "proj_w_pct", 0.0, 100.0,
                   None if first is None else float(first), 0.25)  # fmt: skip
    return {
        "people": people, "savings": savings, "mode": "dollars" if dollars else "percent",
        "withdrawal": w, "sliders": sliders,
    }  # fmt: skip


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
