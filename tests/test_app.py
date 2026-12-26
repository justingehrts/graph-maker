"""End-to-end checks of the Streamlit app with AppTest. IEM calls are replaced by the saved Ames data."""
import gzip
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import acis
import data_io as dio
import iem
from palette import CHART_PALETTE as PALETTE  # The colors bars and lines may use

APP = str(Path(__file__).parent.parent / "app.py")
FIX = Path(__file__).parent / "fixtures"
DAILY = iem.parse_daily_csv(gzip.open(FIX / "iem_coop_IATAME.csv.gz", "rt").read())
STATIONS = pd.DataFrame({"id": ["IATAME"], "name": ["Ames Area"], "county": ["Story"], "begin": [1893],
                         "ncei91": ["USW00094989"], "label": ["Ames Area (IATAME) · Story Co. · since 1893"]})
NCEI = pd.read_csv(FIX / "ncei_normals_OHTCMH.csv", dtype={"md": str}).set_index("md")  # Stand-in official normals


@pytest.fixture(autouse=True)
def fake_iem(monkeypatch):
    st.cache_data.clear()
    monkeypatch.setattr(iem, "fetch_stations", lambda state: STATIONS)
    monkeypatch.setattr(iem, "fetch_daily", lambda station, state: DAILY.loc[:"2025-10-10"])
    monkeypatch.setattr(iem, "fetch_ncei_normals", lambda station, state, ncei_id: NCEI)
    # ACIS is the default source; the same stand-in data, so every preset test runs offline
    monkeypatch.setattr(acis, "fetch_stations", lambda state: STATIONS.drop(columns="ncei91"))
    monkeypatch.setattr(acis, "fetch_daily", lambda sid: DAILY.loc[:"2025-10-10"])
    monkeypatch.setattr(acis, "fetch_normals", lambda sid: NCEI)


def new(**state):
    at = AppTest.from_file(APP, default_timeout=90)
    state.setdefault("view", "editor")  # Straight to the editor; the gallery has its own tests
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    return at



CHART_CHOICES = {"Bar": ("Bars", "Your table"), "Line": ("Lines", "Your table"),
                 "Year Ranking": ("Bars", "Station: rank a period by year"),
                 "Running Total vs Normal": ("Lines", "Station: season-to-date total vs normal"),
                 "Record & Normal Band": ("Daily climate band", "Station: daily highs and lows"),
                 "Range Bars": ("Range bars", "Station: freeze seasons")}


def set_chart(at, chart_type):
    """Pick the shape and data choice that draw `chart_type` (the chart type radio became these two controls)."""
    shape, choice = CHART_CHOICES[chart_type]
    if at.session_state.shape != shape:
        widget(at, "radio", "Chart type").set_value(shape).run()
    if at.session_state.data_choice != choice:
        widget(at, "selectbox", "Data").set_value(choice).run()
    return at

def problems(at):
    return [e.message for e in at.exception] + [e.value for e in at.error]


def widget(at, kind, label):
    return next(w for w in getattr(at, kind) if w.label == label)


def test_baseline_has_no_errors_or_warnings():
    at = new()
    assert problems(at) == [] and not at.warning


def test_every_setting_change_applies_first_time():
    at = new()
    for v in (40, 50, 60):
        widget(at, "slider", "X axis label size").set_value(v).run()
    assert at.session_state.x_sz == 60


def test_canvas_size_presets():
    at = new()
    widget(at, "button", "Partial screen").click().run()
    assert (at.session_state.width, at.session_state.height) == (1352, 648)
    widget(at, "button", "Full screen").click().run()
    assert (at.session_state.width, at.session_state.height) == (1744, 648)
    assert problems(at) == []


def test_hidden_controls_keep_their_values():
    at = new()
    set_chart(at, "Line")
    widget(at, "slider", "Line thickness").set_value(20).run()
    set_chart(at, "Bar")
    set_chart(at, "Line")
    assert at.session_state.line_width == 20 and problems(at) == []


def test_manual_y_interval_guard():
    at = new()
    widget(at, "checkbox", "Automatic Y interval").uncheck().run()
    widget(at, "number_input", "Y Interval").set_value(0.01).run()
    assert problems(at) == [] and any("too small" in c.value for c in at.caption)


def test_highlight_by_label_and_paste():
    at = new()
    hl = widget(at, "multiselect", "Highlight Points")
    assert hl.options == ["Mon", "Tue", "Wed", "Thu", "Fri"] and hl.value == []
    hl.set_value(["Tue", "Fri"]).run()
    assert at.session_state.highlight_idxs == [1, 4] and problems(at) == []
    at.text_area[0].input("Day\tHigh\nSat\t70°\nSun\t72°\n").run()
    widget(at, "button", "Use pasted data").click().run()
    assert at.session_state.datasets["Basic"]["Label"].tolist() == ["Sat", "Sun"]
    assert widget(at, "multiselect", "Highlight Points").options == ["Sat", "Sun"]
    assert at.session_state.highlight_idxs == [1] and problems(at) == []  # Row 4 is gone; row 1 (Sun) stays


def test_paste_with_extra_and_duplicate_columns():
    at = new()
    at.text_area[0].input("Day\tHigh\tLow\tHigh\tLow\nSat\t70\t50\t71\t51\tx\n").run()
    widget(at, "button", "Use pasted data").click().run()
    assert problems(at) == []
    assert at.session_state.datasets["Basic"].values.tolist() == [["Sat", 70.0, 50.0]]


@pytest.mark.parametrize("chart", ["Running Total vs Normal", "Record & Normal Band", "Year Ranking"])
def test_presets_render_sample_data(chart):
    at = new()
    set_chart(at, chart)
    assert problems(at) == []
    assert any(m.value.startswith("**") for m in at.markdown)  # The summary line


def test_switching_chart_types_keeps_each_table():
    at = new()
    set_chart(at, "Year Ranking")
    at.text_area[0].input("Year\tValue\n2001\t5\n2002\t7\n").run()
    widget(at, "button", "Use pasted data").click().run()
    set_chart(at, "Bar")
    set_chart(at, "Year Ranking")
    assert at.session_state.datasets["Year Ranking"]["Year"].tolist() == ["2001", "2002"]
    assert at.session_state.datasets["Basic"]["Label"].iloc[0] == "Mon"


def use_station(chart, **choices):
    at = new(chart_type=chart, iem_state="IA", iem_station="IATAME", **choices)
    widget(at, "button", "Build from station data").click().run()
    assert problems(at) == []
    return at


def test_running_total_from_iem():
    at = use_station("Running Total vs Normal", rt_year=2025)
    df = at.session_state.datasets["Running Total vs Normal"]
    assert df["Date"].iloc[0] == pd.Timestamp("2025-01-01") and df["Date"].iloc[-1] == pd.Timestamp("2025-10-10")
    assert at.session_state.source_notes["Running Total vs Normal"].startswith("ACIS · Ames Area (IATAME)")
    assert at.session_state.num_suffix == '"'
    assert any("Through Oct 10" in m.value for m in at.markdown)
    assert "wettest:" in at.session_state.source_notes["Running Total vs Normal"]
    assert df["Range Max"].notna().all()


def test_record_band_from_iem():
    at = use_station("Record & Normal Band", rb_mode="Month", rb_month="July", rb_year=2025)
    df = at.session_state.datasets["Record & Normal Band"]
    assert len(df) == 31 and at.session_state.num_suffix == "°"


def test_record_band_full_year_like_autoplot_113():
    at = use_station("Record & Normal Band", rb_mode="Full year", rb_year=2025)
    df = at.session_state.datasets["Record & Normal Band"]
    assert len(df) == 365 and df["Actual High"].iloc[-1] != df["Actual High"].iloc[-1]  # Blank after Oct 10
    assert at.session_state.rb_style == "Bars"
    for style in ("Simple", "Layered"):
        widget(at, "radio", "Band style").set_value(style).run()
        assert problems(at) == []


def test_year_ranking_from_iem():
    at = use_station("Year Ranking", yr_var="Total snowfall", yr_period="Season", yr_season="Winter (Dec–Feb)",
                     yr_max_missing=20)
    df = at.session_state.datasets["Year Ranking"]
    assert df["Year"].iloc[-1] == "2024-25"
    assert at.session_state.yr_word == "snowiest"
    assert any("2024-25:" in m.value and "snowiest of" in m.value for m in at.markdown)
    assert at.session_state.yr_order == "By year"
    widget(at, "checkbox", "Trend line").check().run()
    widget(at, "radio", "Order").set_value("Sorted").run()
    widget(at, "radio", "Style").set_value("Line").run()
    assert problems(at) == []


def test_year_ranking_says_when_latest_year_is_left_out():
    # Ames is missing 16 snow reports in winter 2024-25, more than the default allowance of 3
    at = use_station("Year Ranking", yr_var="Total snowfall", yr_period="Season", yr_season="Winter (Dec–Feb)")
    assert "2024-25 is left out" in at.session_state.source_notes["Year Ranking"]
    assert any("2024-25 is left out" in c.value for c in at.caption)


def test_running_total_uses_official_ncei_normals():
    at = use_station("Running Total vs Normal", rt_year=2025)
    df = at.session_state.datasets["Running Total vs Normal"]
    days = pd.date_range("2025-01-01", "2025-10-10").strftime("%m%d")
    assert df["Normal"].iloc[-1] == round(NCEI["precip"].reindex(days).sum(), 2)
    assert "NCEI 1991–2020 normals (ACIS)" in at.session_state.source_notes["Running Total vs Normal"]
    assert at.session_state.source_notes["Running Total vs Normal"].startswith("ACIS · ")


def test_full_record_option():
    at = use_station("Record & Normal Band", rb_mode="Month", rb_month="July", rb_year=2025, normal_period="Full record")
    assert "full-record averages" in at.session_state.source_notes["Record & Normal Band"]


def test_missing_ncei_normals_offer_station_averages(monkeypatch):
    def unavailable(sid):
        raise iem.NormalsUnavailable("Couldn't get the NCEI normals from ACIS: timeout.")
    monkeypatch.setattr(acis, "fetch_normals", unavailable)
    at = new(chart_type="Running Total vs Normal", iem_state="IA", iem_station="IATAME", rt_year=2025)
    before = at.session_state.datasets["Running Total vs Normal"].copy()
    widget(at, "button", "Build from station data").click().run()
    assert problems(at) == [] and any("Couldn't get the NCEI normals" in w.value for w in at.warning)
    assert at.session_state.datasets["Running Total vs Normal"].equals(before)  # Nothing unofficial built
    widget(at, "button", "Use 1991–2020 station averages instead").click().run()
    note = at.session_state.source_notes["Running Total vs Normal"]
    assert "1991–2020 station averages (not official NCEI normals)" in note
    assert at.session_state.normals_fallback is True and not at.warning


def test_acis_outage_offers_iem(monkeypatch):
    def down(*a):
        raise acis.ACISError("Couldn't get data from ACIS, the NWS climate data service (ConnectionError).")
    monkeypatch.setattr(acis, "fetch_stations", down)
    monkeypatch.setattr(acis, "fetch_daily", down)
    at = new(chart_type="Running Total vs Normal", iem_state="IA", iem_station="IATAME")
    assert not at.exception and any("Couldn't get data from ACIS" in e.value for e in at.error)
    widget(at, "button", "Use IEM data instead").click().run()
    assert at.session_state.data_source == "IEM" and problems(at) == []
    widget(at, "button", "Build from station data").click().run()
    assert at.session_state.source_notes["Running Total vs Normal"].startswith("IEM (unofficial) · ")
    widget(at, "button", "Back to ACIS (official)").click().run()
    assert at.session_state.data_source == "ACIS"


def test_iem_outage_shows_friendly_error(monkeypatch):
    def down(state):
        raise iem.IEMError("Couldn't get data from the Iowa Environmental Mesonet (ConnectionError).")
    monkeypatch.setattr(iem, "fetch_stations", down)
    at = new(chart_type="Running Total vs Normal", data_source="IEM")
    assert not at.exception and any("Couldn't get data" in e.value for e in at.error)


XMACIS_LAST = (FIX / "xmacis_last_date_by_year.txt").read_text()


def test_date_values_in_year_ranking():
    at = new()
    set_chart(at, "Year Ranking")
    at.text_area[0].input(XMACIS_LAST).run()
    widget(at, "button", "Use pasted data").click().run()
    assert problems(at) == []
    ss = at.session_state
    assert ss.value_kind == "Date" and ss.yr_word == "latest" and ss.yr_order == "By year"
    df = ss.datasets["Year Ranking"]
    summary = next(m.value for m in at.markdown if m.value.startswith("**2025:"))
    assert "latest of 148 years (Oct 18)" in summary and "average Oct" in summary
    # Trend line labeled in days per decade; Lowest flips the word to "earliest"
    widget(at, "checkbox", "Trend line").check().run()
    widget(at, "radio", "Rank from").set_value("Lowest").run()
    assert problems(at) == [] and ss.yr_word == "earliest"
    assert len(df) == 148


def test_date_values_in_bar_then_numbers_switch_back():
    at = new()
    at.text_area[0].input(XMACIS_LAST).run()
    widget(at, "button", "Use pasted data").click().run()
    assert problems(at) == [] and at.session_state.value_kind == "Date"
    assert at.session_state.datasets["Basic"]["Value 1"].iloc[-1] == 291
    at.text_area[0].input("Day\tHigh\nMon\t70\nTue\t72\n").run()
    widget(at, "button", "Use pasted data").click().run()
    assert problems(at) == [] and at.session_state.value_kind == "Number"


def test_big_basic_chart_thins_labels():
    import charts
    labels = [str(d) for d in pd.date_range("2000-01-01", "2000-12-31").day]
    assert len(charts._thinned(len(labels))) <= 26 and charts._thinned(5) == [0, 1, 2, 3, 4]
    assert 100 in charts._thinned(366, keep=[100])
    at = new()
    at.text_area[0].input("\n".join(f"{l}\t{i % 40}" for i, l in enumerate(labels))).run()
    widget(at, "button", "Use pasted data").click().run()
    assert problems(at) == [] and len(at.session_state.datasets["Basic"]) == 366


def test_autoplot_113_guess_for_basic(monkeypatch):
    raw = pd.DataFrame({"valid": ["2000-01-01T00:00:00", "2000-01-02T00:00:00"], "month": [1, 1], "day": [1, 2],
                        "years": [148, 148], "avg_high": [38.8, 38.6], "max_high": [67, 64]})
    monkeypatch.setattr(iem, "autoplot_meta", lambda n: {"title": "Daily Climatology", "data": True})
    monkeypatch.setattr(iem, "fetch_autoplot_csv", lambda url: raw)
    at = new()
    at.text_input(key="ap_url").input("https://mesonet.agron.iastate.edu/plotting/auto/?q=113&station=OHTCMH").run()
    assert [at.selectbox(key=f"ap_map_113_{t}").value for t in ("Label", "Value 1", "Value 2")] == ["valid", "avg_high", "max_high"]
    widget(at, "button", "Use this autoplot data").click().run()
    assert at.session_state.datasets["Basic"]["Label"].tolist() == ["2000-01-01", "2000-01-02"]


def test_autoplot_import(monkeypatch):
    raw = pd.DataFrame({"yr": [2001, 2002, 2003], "data": [30.5, 41.2, 28.0]})
    monkeypatch.setattr(iem, "autoplot_meta", lambda n: {"title": "Yearly totals", "data": True})
    monkeypatch.setattr(iem, "fetch_autoplot_csv", lambda url: raw)
    at = new(chart_type="Year Ranking")
    at.text_input(key="ap_url").input("https://mesonet.agron.iastate.edu/plotting/auto/?q=189&station=IATAME").run()
    widget(at, "button", "Use this autoplot data").click().run()
    assert problems(at) == []
    assert at.session_state.datasets["Year Ranking"]["Value"].tolist() == [30.5, 41.2, 28.0]
    assert at.session_state.autoplot_mappings["189"] == {"Year": "yr", "Value": "data"}


def test_station_defaults_to_columbus(monkeypatch):
    columbus = pd.DataFrame({"id": ["CMHthr"], "name": ["Columbus Area"], "county": [""], "begin": [1878],
                             "label": ["Columbus Area (CMHthr) · since 1878"]})
    asked = []
    monkeypatch.setattr(acis, "fetch_stations", lambda state: asked.append(state) or columbus)
    at = new(chart_type="Running Total vs Normal")
    assert at.session_state.iem_state == "OH" and at.session_state.iem_station == "CMHthr" and asked == ["OH"]
    assert at.selectbox(key="iem_station").value == "CMHthr" and problems(at) == []


def test_date_tables_show_dates_not_day_numbers():
    at = new()
    at.text_area[0].input(XMACIS_LAST).run()
    widget(at, "button", "Use pasted data").click().run()
    shown = at.dataframe[0].value  # The data editor as displayed
    assert shown["Value 1"].iloc[0] == "Oct 1" and shown["Value 1"].iloc[-1] == "Oct 18"
    assert shown["Value 2"].iloc[0] == ""  # Unused second series stays blank, not "Dec 31"
    # Switching to Numbers shows the stored day numbers; back to Dates restores the dates, data unchanged
    widget(at, "radio", "Values are").set_value("Number").run()
    assert at.dataframe[0].value["Value 1"].iloc[0] == 274
    widget(at, "radio", "Values are").set_value("Date").run()
    assert problems(at) == [] and at.dataframe[0].value["Value 1"].iloc[-1] == "Oct 18"
    assert at.session_state.datasets["Basic"]["Value 1"].iloc[-1] == 291


def test_x_axis_label_choices():
    import charts
    years = [str(y) for y in range(1878, 2026)]
    pick = lambda mode, keep=(): [years[i] for i in charts.label_positions(years, {"x_label_every": mode}, keep)]
    assert pick("Years ending in 0")[:3] == ["1880", "1890", "1900"] and pick("Years ending in 0")[-1] == "2020"
    assert pick("Years ending in 0 or 5")[:3] == ["1880", "1885", "1890"]
    assert pick("Years ending in 0", keep=[147])[-2:] == ["2010", "2025"]  # Kept 2025 pushes out the too-close 2020
    assert len(pick("Every label")) == 148 and pick("Every 10th")[:2] == ["1878", "1888"]
    seasons = ["2019-20", "2020-21", "2021-22"]
    assert charts.label_positions(seasons, {"x_label_every": "Years ending in 0"}) == [1]
    assert charts.label_positions(["Mon", "Tue"], {"x_label_every": "Years ending in 0"}) == [0, 1]  # Not years: Auto
    at = new()
    at.text_area[0].input(XMACIS_LAST).run()
    widget(at, "button", "Use pasted data").click().run()
    for mode in ("Years ending in 0 or 5", "Every label"):
        widget(at, "selectbox", "X axis labels").set_value(mode).run()
        assert problems(at) == []
    set_chart(at, "Year Ranking")
    widget(at, "selectbox", "X axis labels").set_value("Years ending in 0").run()
    assert problems(at) == []


def test_range_bars_from_columbus_station_data(monkeypatch):
    columbus = pd.DataFrame({"id": ["CMHthr"], "name": ["Columbus Area"], "county": [""], "begin": [1878],
                             "label": ["Columbus Area (CMHthr) · since 1878"]})
    monkeypatch.setattr(acis, "fetch_stations", lambda state: columbus)
    at = new(chart_type="Range Bars")  # Columbus Area is the default station
    widget(at, "button", "Build from station data").click().run()
    assert problems(at) == []
    df = at.session_state.datasets["Range Bars"]
    assert len(df) > 100 and at.session_state.value_kind == "Date"
    assert at.session_state.rg_highlight == df["Label"].iloc[-1] == "2025"  # Stand-in data runs through Oct 10, 2025
    assert "growing season: last spring / first fall low ≤ 32°" in at.session_state.source_notes["Range Bars"]
    assert any(m.value.startswith("**2025: ") and "average" in m.value for m in at.markdown)
    assert at.dataframe[0].value["Start"].iloc[0].split()[0] in ("Mar", "Apr", "May")  # Shown as dates
    for label_mode in ("Ends", "Length"):
        widget(at, "radio", "Labels on bars").set_value(label_mode).run()
    widget(at, "radio", "Bar direction").set_value("Vertical").run()
    assert problems(at) == []


def test_bar_direction_options():
    at = new()
    widget(at, "radio", "Bar direction").set_value("Horizontal").run()
    assert problems(at) == []
    set_chart(at, "Year Ranking")
    widget(at, "radio", "Order").set_value("Sorted").run()
    widget(at, "radio", "Bar direction").set_value("Horizontal").run()
    assert problems(at) == [] and any("trend line is available with vertical" in c.value for c in at.caption) is False



BAND_PICKERS = {"rt_env_color", "rt_surplus_color", "rt_deficit_color", "rb_normal_color", "rb_rec_high_color",
                "rb_rec_low_color", "rb_record_color"}


def chips(at, target):
    return [b for b in at.button if b.key and b.key.startswith(f"chip_{target}_")]


@pytest.mark.parametrize("chart", dio.CHART_TYPES)
def test_only_palette_colors_are_offered(chart):
    at = new(chart_type=chart)
    assert problems(at) == []
    assert {p.key for p in at.color_picker} <= BAND_PICKERS  # Shaded bands keep their pickers for now
    assert not chips(at, "text_choice") and len(chips(at, "grid_color")) == 2  # Text is always WI Navy
    assert len(chips(at, "last_c1")) == {"Bar": len(PALETTE) + 3, "Line": len(PALETTE)}.get(chart, 0)  # Gradients for bars
    targets = {b.key[5:].rsplit("_", 1)[0] for b in at.button if b.key and b.key.startswith("chip_")}
    for t in targets:  # Every default is one of the colors offered for it
        assert any(at.session_state[t] in b.help for b in chips(at, t)), t


def test_clicking_a_chiclet_sets_the_color():
    at = new()
    chips(at, "last_c1")[list(PALETTE).index("Coral")].click().run()
    assert at.session_state.last_c1 == PALETTE["Coral"]
    assert "(selected)" in chips(at, "last_c1")[list(PALETTE).index("Coral")].help


def test_gradients_are_offered_for_bars_only():
    at = new()
    assert len(chips(at, "last_c1")) == len(PALETTE) + 3
    chips(at, "last_c1")[len(PALETTE)].click().run()  # Navy Gradient
    assert at.session_state.last_c1 == "#045EA8-#022E67" and problems(at) == []
    set_chart(at, "Line")
    assert len(chips(at, "last_c1")) == len(PALETTE) and problems(at) == []  # The line uses WI Navy


def test_label_position_inside():
    at = new(show_values=True)
    widget(at, "radio", "Label position").set_value("Inside").run()
    assert at.session_state.value_pos == "Inside" and problems(at) == []
    set_chart(at, "Line")
    assert not [r for r in at.radio if r.label == "Label position"]


def test_label_strip_choice_for_vertical_charts_only():
    at = new()
    assert widget(at, "selectbox", "Navy strip behind X axis labels").value == "All labels"
    assert not [m for m in at.multiselect if m.label == "Labels with a strip"]
    widget(at, "selectbox", "Navy strip behind X axis labels").set_value("Only chosen labels").run()
    widget(at, "multiselect", "Labels with a strip").set_value([1, 2]).run()
    assert at.session_state.strip_idxs == [1, 2] and problems(at) == []
    widget(at, "radio", "Bar direction").set_value("Horizontal").run()
    assert not [c for c in at.selectbox if c.label == "Navy strip behind X axis labels"] and problems(at) == []


def test_chosen_strip_choice_is_reset_for_charts_that_cannot_use_it():
    at = new()
    widget(at, "selectbox", "Navy strip behind X axis labels").set_value("Only chosen labels").run()
    set_chart(at, "Year Ranking")
    assert at.session_state.x_label_strip == "All labels" and problems(at) == []


def test_narrow_partial_preset_and_custom_caption():
    at = new()
    widget(at, "button", "Narrow partial").click().run()
    assert (at.session_state.width, at.session_state.height) == (1120, 648) and problems(at) == []
    widget(at, "number_input", "Width (px)").set_value(1000).run()
    assert any("Custom size" in c.value for c in at.caption)


def test_clean_look_is_a_shortcut_for_the_separate_controls():
    at = new()
    widget(at, "button", "Clean").click().run()
    assert (at.session_state.y_show, at.session_state.grid_show, at.session_state.show_values) == (False, False, True)
    assert widget(at, "checkbox", "Show Y axis labels").value is False  # Still its own control
    widget(at, "checkbox", "Show gridlines").set_value(True).run()  # Changing one leaves the others alone
    assert at.session_state.y_show is False and at.session_state.show_values is True
    widget(at, "button", "Standard").click().run()
    assert (at.session_state.y_show, at.session_state.grid_show, at.session_state.show_values) == (True, True, False)
    assert problems(at) == []


def test_note_size_appears_with_a_note():
    at = new()
    assert not [s for s in at.slider if s.label == "Note size"]
    next(w for w in at.text_input if w.label == "Note at top left").set_value("AVG. HIGH: 39°").run()
    widget(at, "slider", "Note size").set_value(40).run()
    assert at.session_state.note_sz == 40 and problems(at) == []


def test_white_is_not_a_bar_or_line_color():
    at = new()
    assert not [b for b in at.button if b.key and b.key.startswith("chip_last_c1_") and "#FFFFFF" in b.help]
    assert not [b for b in chips(at, "grid_color") if "#FFFFFF" in b.help]  # Nor can gridlines be White


def test_autoplot_98_days_as_labels(monkeypatch):
    table = pd.DataFrame({"sday": iem.sday_labels(pd.Series(["0901", "0902", "0903"])), "hit": [21, 20, 15],
                          "total": [134, 134, 134], "freq": [15.7, 14.9, 11.2]})
    monkeypatch.setattr(iem, "autoplot_meta", lambda n: {"title": "Day of Month Frequency", "data": True})
    monkeypatch.setattr(iem, "fetch_autoplot_csv", lambda url: table)
    at = new()
    at.text_input(key="ap_url").input("https://mesonet.agron.iastate.edu/plotting/auto/?q=98").run()
    widget(at, "button", "Use this autoplot data").click().run()
    assert problems(at) == []
    assert at.session_state.datasets["Basic"]["Label"].tolist() == ["1", "2", "3"]


def test_pasting_an_xmacis_csv_with_a_rank_column():
    at = new(chart_type="Year Ranking")
    at.text_area(key="paste_text").input(
        "Rank, Year, HighestMaxTemperature, MissingCount\n-, 1878, 94, 181\n-, 1879, 96, 0\n-, 1880, 97, 0").run()
    widget(at, "button", "Use pasted data").click().run()
    assert problems(at) == []
    df = at.session_state.datasets["Year Ranking"]
    assert df["Year"].tolist() == ["1878", "1879", "1880"] and df["Value"].tolist() == [94.0, 96.0, 97.0]


def test_axis_range_boxes():
    at = new()
    assert at.session_state.y_min is None and at.session_state.y_max is None
    widget(at, "number_input", "Y maximum").set_value(100).run()
    widget(at, "number_input", "Y minimum").set_value(10).run()
    assert (at.session_state.y_min, at.session_state.y_max) == (10, 100) and problems(at) == []
    assert not [c for c in at.caption if "must be below" in c.value]
    widget(at, "number_input", "Y minimum").set_value(150).run()  # Reversed: warned about, chart still draws
    assert any("must be below" in c.value for c in at.caption) and problems(at) == []


def test_axis_range_boxes_hidden_for_dates():
    at = new(chart_type="Range Bars", value_kind="Date")
    assert not [n for n in at.number_input if n.label in ("Y minimum", "Y maximum")] and problems(at) == []


def test_running_total_season_starts():
    at = new(chart_type="Running Total vs Normal", iem_state="IA", iem_station="IATAME")
    assert widget(at, "selectbox", "Season starts").options == ["Jan 1", "Mar 1", "Jun 1", "Jul 1", "Sep 1", "Oct 1", "Dec 1"]


@pytest.mark.parametrize("start, year, through, first", [
    ("Dec 1", 2024, "2025-02-28", "2024-12-01"), ("Mar 1", 2025, "2025-05-31", "2025-03-01"),
    ("Jun 1", 2025, "2025-08-31", "2025-06-01"), ("Sep 1", 2024, "2024-11-30", "2024-09-01")])
def test_running_total_from_a_meteorological_start(start, year, through, first):
    at = use_station("Running Total vs Normal", rt_start=start, rt_year=year, rt_to_latest=False,
                     rt_end=pd.Timestamp(through).date())
    df = at.session_state.datasets["Running Total vs Normal"]
    assert df["Date"].iloc[0] == pd.Timestamp(first) and df["Date"].iloc[-1] == pd.Timestamp(through)
    assert df["Observed"].is_monotonic_increasing and df["Normal"].iloc[-1] > 0
    assert f"{year}-{str(year + 1)[-2:]}" in at.session_state.source_notes["Running Total vs Normal"]


def test_climo_band_name():
    at = new()
    options = widget(at, "radio", "Chart type").options
    assert "Daily climate band" in options and "★ Record Band" not in options
    at = new(chart_type="Record & Normal Band")  # The saved name inside projects is unchanged
    assert any(m.value.startswith("Each day's high and low") for m in at.caption) and problems(at) == []


def test_range_bars_monthly_totals_from_station_data(monkeypatch):
    columbus = pd.DataFrame({"id": ["CMHthr"], "name": ["Columbus Area"], "county": [""], "begin": [1878],
                             "label": ["Columbus Area (CMHthr) · since 1878"]})
    monkeypatch.setattr(acis, "fetch_stations", lambda state: columbus)
    at = new(chart_type="Range Bars", rg_source="Monthly totals")
    widget(at, "button", "Build from station data").click().run()
    assert problems(at) == []
    df = at.session_state.datasets["Range Bars"]
    assert df["Label"].tolist() == ["Dec.", "Jan.", "Feb."] and at.session_state.value_kind == "Number"
    assert df["Normal"].notna().all() and df[[f"Dot {i}" for i in range(1, 6)]].notna().any().all()
    assert len(at.session_state.rg_dot_years.split(",")) == 5 and at.session_state.num_suffix == '"'
    assert "snowfall by month" in at.session_state.source_notes["Range Bars"]
    widget(at, "checkbox", "Normal tick").set_value(False).run()
    widget(at, "radio", "Dot colors").set_value("Each year").run()
    assert problems(at) == [] and at.session_state.rg_dot_mode == "Each year"
    widget(at, "selectbox", "Months").set_value("One month").run()
    widget(at, "button", "Build from station data").click().run()
    assert at.session_state.datasets["Range Bars"]["Label"].tolist() == ["Dec."] and problems(at) == []


def test_range_bars_each_year_dot_colors(monkeypatch):
    from palette import RELATED_COLORS
    columbus = pd.DataFrame({"id": ["CMHthr"], "name": ["Columbus Area"], "county": [""], "begin": [1878],
                             "label": ["Columbus Area (CMHthr) · since 1878"]})
    monkeypatch.setattr(acis, "fetch_stations", lambda state: columbus)
    at = new(chart_type="Range Bars", rg_source="Monthly totals")
    widget(at, "button", "Build from station data").click().run()
    widget(at, "radio", "Dot colors").set_value("Each year").run()
    year = at.session_state.rg_dot_years.split(",")[-1].strip()
    chips = [b for b in at.button if b.key and b.key.startswith("chip_rg_dot_c5_")]
    assert len(chips) == len(PALETTE) + 14 and any(RELATED_COLORS["Green (light)"] in b.help for b in chips)  # Palette plus related colors
    next(b for b in chips if RELATED_COLORS["Green (light)"] in b.help).click().run()
    assert at.session_state.rg_dot_c5 == RELATED_COLORS["Green (light)"] and problems(at) == []


def test_range_bars_legend_is_its_own_png_with_editable_wording(monkeypatch):
    columbus = pd.DataFrame({"id": ["CMHthr"], "name": ["Columbus Area"], "county": [""], "begin": [1878],
                             "label": ["Columbus Area (CMHthr) · since 1878"]})
    monkeypatch.setattr(acis, "fetch_stations", lambda state: columbus)
    at = new(chart_type="Range Bars", rg_source="Monthly totals")
    widget(at, "button", "Build from station data").click().run()
    shown = lambda: any("alt='Legend'" in m.value for m in at.markdown)
    assert shown() and any("not part of the chart" in c.value for c in at.caption)
    names = [w.label for w in at.text_input]
    assert "Normal" in names and "Range (least to most)" in names
    next(w for w in at.text_input if w.label == "Normal").set_value("Average").run()
    assert at.session_state.leg_rg_normal == "Average" and shown() and problems(at) == []
    widget(at, "slider", "Legend text size").set_value(40).run()
    assert at.session_state.legend_sz == 40 and problems(at) == []
    widget(at, "radio", "Dot colors").set_value("Each year").run()
    assert len([w for w in at.text_input if w.label.isdigit()]) == 5  # One wording box per year dot
    widget(at, "checkbox", "Normal tick").set_value(False).run()
    assert "Normal" not in [w.label for w in at.text_input] and problems(at) == []


def test_charts_without_a_key_have_no_legend():
    at = new()
    assert not any("alt='Legend'" in m.value for m in at.markdown) and not [s for s in at.slider if s.label == "Legend text size"]


def test_gallery_first_then_editor():
    at = AppTest.from_file(APP, default_timeout=90)
    at.run()
    assert problems(at) == [] and any("What should it look like?" in m.value for m in at.markdown)
    assert [b.label for b in at.button if b.label.startswith("Use ")] == [
        "Use bars", "Use lines", "Use range bars", "Use daily climate band"]
    assert not [r for r in at.radio if r.label == "Chart type"]  # No editor yet
    widget(at, "button", "Use range bars").click().run()
    assert at.session_state.view == "editor" and at.session_state.chart_type == "Range Bars"
    assert at.session_state.data_choice == "Your table" and problems(at) == []
    assert not [e for e in at.expander if e.label.startswith("Station data from")]  # Your table: no station panel
    widget(at, "button", "All chart types").click().run()
    assert any("What should it look like?" in m.value for m in at.markdown)
    widget(at, "button", "Back to the current graphic").click().run()
    assert at.session_state.chart_type == "Range Bars" and at.session_state.view == "editor"


def test_shape_and_data_choices_map_to_chart_types():
    at = new()
    for chart_type, (shape, choice) in CHART_CHOICES.items():
        set_chart(at, chart_type)
        assert at.session_state.chart_type == chart_type and problems(at) == [], chart_type
        station_panel = [e for e in at.expander if e.label.startswith("Station data from")]
        assert bool(station_panel) == choice.startswith("Station"), chart_type
    widget(at, "selectbox", "Data").set_value("Station: monthly totals vs normal").run()
    assert at.session_state.rg_source == "Monthly totals" and problems(at) == []
    assert widget(at, "selectbox", "Data").options == ["Your table", "Station: freeze seasons",
                                                       "Station: monthly totals vs normal"]


def test_range_bar_data_choices_keep_their_own_tables():
    at = new()
    set_chart(at, "Range Bars")
    widget(at, "selectbox", "Data").set_value("Your table").run()
    at.text_area[0].input("Label\tStart\tEnd\nA\t1\t5\nB\t2\t9\n").run()
    widget(at, "button", "Use pasted data").click().run()
    assert at.session_state.datasets["Range Bars"]["Label"].tolist() == ["A", "B"]
    widget(at, "selectbox", "Data").set_value("Station: freeze seasons").run()
    assert at.session_state.datasets["Range Bars"]["Label"].tolist() != ["A", "B"]
    widget(at, "selectbox", "Data").set_value("Your table").run()
    assert at.session_state.datasets["Range Bars"]["Label"].tolist() == ["A", "B"] and problems(at) == []


def test_loaded_project_picks_its_shape():
    at = new(chart_type="Year Ranking")
    assert (at.session_state.shape, at.session_state.data_choice) == ("Bars", "Station: rank a period by year")
    at = new(chart_type="Range Bars", rg_source="Monthly totals")
    assert at.session_state.data_choice == "Station: monthly totals vs normal" and problems(at) == []


def test_climo_band_new_controls():
    at = new(chart_type="Record & Normal Band")
    for label in ("Record bands", "Record lines"):
        assert widget(at, "checkbox", label).value is True
    for label in ("Record band opacity", "Normal range opacity", "Record line thickness"):
        assert label in [s.label for s in at.slider]
    widget(at, "checkbox", "Record bands").set_value(False).run()
    assert "Record band opacity" not in [s.label for s in at.slider] and problems(at) == []
    widget(at, "slider", "Normal range opacity").set_value(0.4).run()
    widget(at, "selectbox", "Date label spacing").set_value("Every day").run()
    widget(at, "selectbox", "Date labels").set_value("Numeric (4/1)").run()
    assert at.session_state.rb_normal_alpha == 0.4 and at.session_state.date_every == "Every day"
    assert problems(at) == []
    # The two date controls also reach the Running Total chart, which shares the date axis
    set_chart(at, "Running Total vs Normal")
    assert problems(at) == [] and "Date label spacing" in [s.label for s in at.selectbox]


def test_opens_at_full_screen_size():
    at = new()
    assert (at.session_state.width, at.session_state.height) == (1744, 648)
    assert at.session_state.value_sz == 36  # On-air value labels are big


def test_max_preview_toggle_and_legend_capitals():
    at = new(chart_type="Record & Normal Band")
    assert widget(at, "checkbox", "What would this look like in a Max graphic?").value is False
    widget(at, "checkbox", "What would this look like in a Max graphic?").set_value(True).run()
    assert problems(at) == [] and any("sample frame" in c.value for c in at.caption)
    assert widget(at, "checkbox", "All capitals").value is True
    widget(at, "checkbox", "All capitals").set_value(False).run()
    assert at.session_state.legend_caps is False and problems(at) == []
    assert at.session_state.legend_sz == 23  # About the size of the legend bar on air


def test_make_mp4_for_the_chart_and_flag_it_when_the_chart_changes():
    at = new(width=320, height=180, vid_seconds=1.0)
    assert widget(at, "selectbox", "Reveal").value == "Grow (staggered)"  # The first reveal that suits bars
    widget(at, "button", "Make MP4").click().run()
    made = at.session_state.video
    assert made["data"][4:8] == b"ftyp" and problems(at) == []
    assert not any("changed since the last video" in c.value for c in at.caption)
    widget(at, "slider", "Seconds of motion").set_value(2.0).run()
    assert any("changed since the last video" in c.value for c in at.caption)


def test_reveal_choices_follow_the_chart_type():
    at = new(chart_type="Line")
    assert widget(at, "selectbox", "Reveal").value == "Draw on" and widget(at, "selectbox", "Reveal").options == ["Draw on", "Wipe"]
    at = new(chart_type="Running Total vs Normal")
    assert [c for c in at.checkbox if c.label.startswith("Counter at the top left")]
    widget(at, "selectbox", "Reveal").set_value("Wipe").run()
    assert not [c for c in at.checkbox if c.label.startswith("Counter at the top left")] and problems(at) == []
    set_chart(at, "Bar")
    assert widget(at, "selectbox", "Reveal").value == "Wipe" and problems(at) == []
