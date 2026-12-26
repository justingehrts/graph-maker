"""Rendering checks for the horizontal and floating-bar options (every combination draws without errors)."""
import io
import math
import re
from pathlib import Path

import matplotlib.colors
from matplotlib.transforms import Bbox
import pandas as pd
from PIL import Image
from matplotlib.backends.backend_agg import FigureCanvasAgg
import pytest

import charts
import data_io as dio

APP = Path(__file__).parent.parent / "app.py"
ns = {"charts": charts}  # (state_defaults uses charts.LEGEND_IDS)
exec(re.search(r"state_defaults = \{.*?\n\}", APP.read_text(), re.S).group(0), ns)
BASE = dict(ns["state_defaults"], width=640, height=360)


def draw(ct, df, **kw):
    png, step = charts.render(df, dict(BASE, chart_type=ct, **kw), "#022E67")
    assert png[:4] == b"\x89PNG" and step > 0
    return png


@pytest.mark.parametrize("two", [False, True])
@pytest.mark.parametrize("kind", ["Number", "Date"])
def test_horizontal_bar(two, kind):
    df = pd.DataFrame({"Label": ["Columbus", "Dayton", "Cincinnati"], "Value 1": [2.4, -0.6, 1.1], "Value 2": [1.0, 0.5, -1.5]})
    if kind == "Date":
        df[["Value 1", "Value 2"]] = [[280, 290], [275, 300], [295, 285]]
    draw("Bar", df, bar_orient="Horizontal", show_v2=two, show_values=True, highlight_idxs=[0], value_kind=kind)


@pytest.mark.parametrize("style", ["Bars", "Dots"])
@pytest.mark.parametrize("order", ["Sorted", "By year"])
def test_horizontal_year_ranking(style, order):
    df = dio.sample_data("Year Ranking")
    draw("Year Ranking", df, yr_orient="Horizontal", yr_style=style, yr_order=order, yr_top_n=15, show_values=True,
         yr_callout=True, yr_avg_label=True, yr_trend=True)  # Trend is skipped when horizontal


@pytest.mark.parametrize("orient", ["Horizontal", "Vertical"])
@pytest.mark.parametrize("labels", ["None", "Ends", "Length"])
def test_range_bars(orient, labels):
    df = dio.sample_data("Range Bars")
    df.loc[len(df)] = ["2026", 112.0, float("nan")]  # No fall freeze yet
    opts = dict(value_kind="Date", rg_orient=orient, rg_labels=labels, rg_highlight="2025", rg_callout=True,
                y_start_zero=False)
    draw("Range Bars", df, **opts)
    assert charts.summary(df, dict(BASE, chart_type="Range Bars", **opts)).startswith("2025: ")


def test_range_bars_season_across_new_year_and_numbers():
    snow = pd.DataFrame({"Label": ["2023-24", "2024-25"], "Start": [316.0, 333.0], "End": [94.0, 74.0]})  # Nov -> Apr
    s = dict(BASE, chart_type="Range Bars", value_kind="Date", rg_highlight="2024-25")
    d = charts.range_series(snow, s)
    assert (d["End"] > d["Start"]).all()
    # Average dates and average length always agree (Nov 21 to Mar 25 is 124 days)
    assert charts.summary(snow, s) == "2024-25: Nov 29 – Mar 15 (106 days) · average Nov 21 – Mar 25 (124 days)"
    temps = pd.DataFrame({"Label": ["Columbus", "Dayton"], "Start": [41.0, 39.0], "End": [68.0, 66.0]})
    s = dict(BASE, chart_type="Range Bars", value_kind="Number", rg_highlight="", num_suffix="°")
    assert charts.summary(temps, s) == "Average 40° – 67° (27°)"
    draw("Range Bars", temps, value_kind="Number", rg_labels="Length")


def test_range_bars_last_n_rows():
    df = dio.sample_data("Range Bars")
    assert len(charts.range_series(df, dict(BASE, value_kind="Date", rg_last_n=10))) == 10


NAVY_GRAD, BLUE_GRAD = "#045EA8-#022E67", "#59C8FF-#99DDFF"


def drawn_axes(monkeypatch, ct, df, **kw):
    """Render, returning the chart's axes so tests can look at what was drawn."""
    seen = {}
    real = charts._finish
    monkeypatch.setattr(charts, "_finish", lambda fig, ax, *a, **k: seen.setdefault("ax", ax) and real(fig, ax, *a, **k))
    draw(ct, df, **kw)
    return seen["ax"]


@pytest.mark.parametrize("orient", ["Vertical", "Horizontal"])
def test_gradient_bars_and_inside_labels(monkeypatch, orient):
    df = pd.DataFrame({"Label": ["Mon", "Tue", "Wed"], "Value 1": [80, 2, 60], "Value 2": [None] * 3})
    ax = drawn_axes(monkeypatch, "Bar", df, bar_orient=orient, last_c1=BLUE_GRAD, highlight_idxs=[2],
                    highlight_color=NAVY_GRAD, show_values=True, value_pos="Inside")
    assert len(ax.images) == 3  # One gradient per bar
    labels = {t.get_text(): t for t in ax.texts}
    assert labels["80"].get_color() == "#022E67"  # WI Navy on Highlight Blue
    assert labels["60"].get_color() == "#FFFFFF"  # White on navy
    assert labels["2"].get_color() == "#022E67"  # Too short: past the end, in the axis color
    assert labels["80"].get_position()[1 if orient == "Vertical" else 0] < 80  # Inside the bar


def test_gradient_bars_in_year_ranking_and_range_bars(monkeypatch):
    ax = drawn_axes(monkeypatch, "Year Ranking", dio.sample_data("Year Ranking"), yr_color=NAVY_GRAD, yr_top_n=10)
    assert len(ax.images) >= 10
    ax = drawn_axes(monkeypatch, "Range Bars", dio.sample_data("Range Bars"), rg_color=BLUE_GRAD, value_kind="Date")
    assert ax.images


def test_gradient_colors_become_solid_for_lines():
    draw("Line", pd.DataFrame({"Label": ["a", "b"], "Value 1": [1, 2], "Value 2": [None, None]}), last_c1=NAVY_GRAD,
         highlight_idxs=[0], highlight_color=BLUE_GRAD)
    draw("Year Ranking", dio.sample_data("Year Ranking"), yr_style="Dots", yr_color=NAVY_GRAD)


def strips(ax):
    return [p for p in ax.patches if not p.get_clip_on() and p.get_facecolor()[:3] == (2 / 255, 46 / 255, 103 / 255)]


@pytest.mark.parametrize("ct", dio.CHART_TYPES)
def test_label_strip_on_every_vertical_chart(monkeypatch, ct):
    kw = dict(bar_orient="Vertical", yr_orient="Vertical", rg_orient="Vertical", x_rot=45, value_kind="Date" if ct == "Range Bars" else "Number")
    ax = drawn_axes(monkeypatch, ct, dio.sample_data(dio.schema_key(ct)), **kw)
    assert len(strips(ax)) == 1
    assert all(t.get_color() == "#FFFFFF" for t in ax.get_xticklabels() if t.get_text())


def test_no_strip_when_off_or_horizontal(monkeypatch):
    df = dio.sample_data("Basic")
    assert not strips(drawn_axes(monkeypatch, "Bar", df, x_label_strip="None"))
    ax = drawn_axes(monkeypatch, "Bar", df, bar_orient="Horizontal")
    assert not strips(ax) and all(t.get_color() == "#022E67" for t in ax.get_yticklabels())


def test_fonts_by_role():
    """The style guide's weights: Extrabold for data, Semibold for both axes."""
    fonts, fallback = charts.load_fonts()
    assert fallback is False
    assert {r: Path(f.get_file()).name for r, f in fonts.items()} == {
        "data": "proximanova-extrabold.ttf", "label": "proximanova-semibold.ttf", "support": "proximanova-semibold.ttf"}
    assert charts._font_file("NoSuchFont.ttf") is None


def test_chart_text_uses_the_weights_for_its_role(monkeypatch):
    df = pd.DataFrame({"Label": ["Mon", "Tue"], "Value 1": [40, 80], "Value 2": [None, None]})
    ax = drawn_axes(monkeypatch, "Bar", df, show_values=True)
    name = lambda t: Path(t.get_fontproperties().get_file()).name
    assert {name(t) for t in ax.texts} == {"proximanova-extrabold.ttf"}  # Value labels
    assert {name(t) for t in ax.get_xticklabels()} == {"proximanova-semibold.ttf"}  # Category names
    assert {name(t) for t in ax.get_yticklabels()} == {"proximanova-semibold.ttf"}  # Numbers
    ax = drawn_axes(monkeypatch, "Bar", df, bar_orient="Horizontal")
    assert {name(t) for t in ax.get_yticklabels()} == {"proximanova-semibold.ttf"}
    assert {name(t) for t in ax.get_xticklabels()} == {"proximanova-semibold.ttf"}


def test_axis_text_is_semibold_with_bold_formatting(monkeypatch):
    """Axis text is the Semibold file with a bold outline added (as Max does it); data labels are not outlined."""
    df = pd.DataFrame({"Label": ["Mon", "Tue"], "Value 1": [40, 80], "Value 2": [None, None]})
    ax = drawn_axes(monkeypatch, "Bar", df, show_values=True)
    ticks = [t for t in ax.get_xticklabels() + ax.get_yticklabels() if t.get_text()]
    assert ticks and all(Path(t.get_fontproperties().get_file()).name == "proximanova-semibold.ttf" for t in ticks)
    for t in ticks:
        (effect,) = t.get_path_effects()
        assert effect._gc["linewidth"] == pytest.approx(charts.AXIS_BOLD * t.get_fontsize())
    assert not any(t.get_path_effects() for t in ax.texts)  # Data labels stay plain Extrabold


def test_digits_are_proportional():
    """A 1 is narrower than a 0, as in Max (the font's AAT tables would otherwise make every digit as wide as a 0)."""
    from matplotlib.textpath import text_to_path
    for role, fp in charts.load_fonts()[0].items():
        width = lambda s: text_to_path.get_text_width_height_descent(s, fp.copy(), False)[0]
        assert width("11") < 0.8 * width("00"), role
        assert Path(fp.get_file()).name.startswith("proximanova-")  # Same file names, whichever copy is used


def test_missing_fonts_fall_back(monkeypatch):
    monkeypatch.setattr(charts, "_font_file", lambda name: None)
    charts.load_fonts.cache_clear()
    try:
        fonts, fallback = charts.load_fonts()
        assert fallback is True and fonts["data"].get_weight() == "bold" and fonts["support"].get_weight() == "normal"
        draw("Bar", pd.DataFrame({"Label": ["a"], "Value 1": [1], "Value 2": [None]}), show_values=True)
    finally:
        charts.load_fonts.cache_clear()


# --- Fitting the X axis labels ---

CITIES = ["Cincinnati", "Columbus", "Cleveland", "Dayton", "Toledo", "Akron", "Youngstown", "Mansfield", "Zanesville",
          "Wilmington", "Lima", "Springfield"]
AIRPORTS = ["Cincinnati/Northern Kentucky", "Columbus Port Columbus Intl", "Cleveland Hopkins Intl",
            "Dayton Intl Airport", "Toledo Express"]


FULL = dict(width=1920, height=1080)  # A real canvas; the 640-pixel test default is far tighter than anything used on air


def basic(labels):
    return pd.DataFrame({"Label": labels, "Value 1": range(10, 10 + len(labels)), "Value 2": [None] * len(labels)})


def visible_labels(monkeypatch, ct, df, **kw):
    """(text, pixel box) of each category label that ends up on the chart, left to right. Measured just before the
    figure is closed, while it can still be laid out."""
    seen = []
    real_close = charts.plt.close

    def measure_then_close(fig):
        ax = fig.axes[0]
        renderer = fig.canvas.get_renderer()
        lo, hi = sorted(ax.get_xlim())
        ticks = [t.label1 for t in ax.xaxis.get_major_ticks() if lo <= t.get_loc() <= hi and t.label1.get_text()]
        seen.extend((t.get_text(), t.get_window_extent(renderer)) for t in ticks)
        real_close(fig)

    monkeypatch.setattr(charts.plt, "close", measure_then_close)
    draw(ct, df, **kw)
    return sorted(seen, key=lambda item: item[1].x0)


def assert_no_overlap(labels):
    for (a, box_a), (b, box_b) in zip(labels, labels[1:]):
        assert box_a.x1 <= box_b.x0, f"{a!r} runs into {b!r}"


@pytest.mark.parametrize("names, kw", [
    (CITIES, {}),
    (AIRPORTS, {}),
    (CITIES, dict(x_label_strip="None")),
    ([str(y) for y in range(1990, 2026)], {}),
    ([str(y) for y in range(1990, 2026)], dict(show_values=True, x_sz=40)),
    ([f"Station {i}" for i in range(30)], {}),
])
def test_x_labels_never_overlap(monkeypatch, names, kw):
    assert_no_overlap(visible_labels(monkeypatch, "Bar", basic(names), **kw))


def test_long_names_wrap_and_every_city_keeps_its_label(monkeypatch):
    shown = [t for t, _ in visible_labels(monkeypatch, "Bar", basic(AIRPORTS), **FULL)]
    assert shown[0] == "Cincinnati/\nNorthern Kentucky" and len(shown) == 5
    cities = [t for t, _ in visible_labels(monkeypatch, "Bar", basic(CITIES), **FULL)]
    assert cities == CITIES  # Names shrink to fit rather than being dropped


def test_years_are_skipped_evenly_and_the_highlighted_one_stays(monkeypatch):
    names = [str(y) for y in range(1990, 2026)]
    shown = [t for t, _ in visible_labels(monkeypatch, "Bar", basic(names), highlight_idxs=[5], **FULL)]
    assert "1995" in shown and 4 < len(shown) < 36  # 1995 isn't on the regular spacing but is kept


def test_explicit_label_spacing_is_respected(monkeypatch):
    names = [str(y) for y in range(1990, 2026)]
    shown = visible_labels(monkeypatch, "Bar", basic(names), x_label_every="Every 2nd")
    assert len(shown) == 18  # Not thinned further, even where they're tight


def test_rotated_labels_still_draw(monkeypatch):
    assert len(visible_labels(monkeypatch, "Bar", basic(AIRPORTS), x_rot=45, **FULL)) == 5
    assert len(visible_labels(monkeypatch, "Line", basic(CITIES), x_rot=-30, **FULL)) == 12


def test_short_labels_are_left_alone(monkeypatch):
    shown = [t for t, _ in visible_labels(monkeypatch, "Bar", basic(["Mon", "Tue", "Wed", "Thu", "Fri"]))]
    assert shown == ["Mon", "Tue", "Wed", "Thu", "Fri"]


# --- Fixed axis range ---

def axis_limits(monkeypatch, ct, df, horizontal=False, **kw):
    seen = {}
    real_close = charts.plt.close

    def grab(fig):
        ax = fig.axes[0]
        seen["limits"] = ax.get_xlim() if horizontal else ax.get_ylim()
        real_close(fig)

    monkeypatch.setattr(charts.plt, "close", grab)
    draw(ct, df, **kw)
    return seen["limits"]


def test_axis_range_settings(monkeypatch):
    df = basic(["a", "b", "c"]).assign(**{"Value 1": [20, 55, 80]})
    auto = axis_limits(monkeypatch, "Bar", df)
    assert auto[0] == 0 and auto[1] > 80  # Headroom above the tallest bar
    assert axis_limits(monkeypatch, "Bar", df, y_max=100) == (0, 100)
    assert axis_limits(monkeypatch, "Bar", df, y_min=10, y_max=100) == (10, 100)
    assert axis_limits(monkeypatch, "Bar", df, y_min=-20)[0] == -20  # Minimum alone; the top stays automatic
    assert axis_limits(monkeypatch, "Bar", df, y_min=None, y_max=None) == auto
    assert axis_limits(monkeypatch, "Bar", df, y_min=90, y_max=50) == auto  # Reversed: ignored
    assert axis_limits(monkeypatch, "Bar", df, y_max=-5) == auto  # Top below the automatic bottom: ignored
    assert axis_limits(monkeypatch, "Bar", df, horizontal=True, bar_orient="Horizontal", y_max=100) == (0, 100)


@pytest.mark.parametrize("ct", ["Line", "Year Ranking", "Running Total vs Normal", "Record & Normal Band", "Range Bars"])
def test_axis_range_on_every_chart_type(monkeypatch, ct):
    df = dio.sample_data(dio.schema_key(ct))
    kw = dict(rg_orient="Vertical") if ct == "Range Bars" else {}
    assert axis_limits(monkeypatch, ct, df, y_min=-50, y_max=500, **kw) == (-50, 500)


def test_axis_range_ignored_for_dates(monkeypatch):
    df = dio.sample_data("Range Bars")
    auto = axis_limits(monkeypatch, "Range Bars", df, value_kind="Date")
    assert axis_limits(monkeypatch, "Range Bars", df, value_kind="Date", y_min=1, y_max=2) == auto


# --- Several highlighted bars ---

def bar_colors(monkeypatch, df, **kw):
    seen = {}
    real_close = charts.plt.close

    def grab(fig):
        seen["colors"] = [matplotlib.colors.to_hex(p.get_facecolor()).upper() for p in fig.axes[0].patches
                          if p.get_clip_on()]
        real_close(fig)

    monkeypatch.setattr(charts.plt, "close", grab)
    draw("Bar", df, **kw)
    return seen["colors"]


def test_several_bars_highlighted(monkeypatch):
    df = basic(list("ABCDE"))
    colors = bar_colors(monkeypatch, df, highlight_idxs=[1, 3], highlight_color="#59C8FF", last_c1="#285DA3")
    assert colors == ["#285DA3", "#59C8FF", "#285DA3", "#59C8FF", "#285DA3"]
    assert bar_colors(monkeypatch, df, highlight_idxs=[], last_c1="#285DA3") == ["#285DA3"] * 5
    assert bar_colors(monkeypatch, df, highlight_idxs=[9, -1], last_c1="#285DA3") == ["#285DA3"] * 5  # Out of range: ignored


def test_every_highlighted_label_is_kept(monkeypatch):
    names = [str(y) for y in range(1990, 2026)]
    shown = [t for t, _ in visible_labels(monkeypatch, "Bar", basic(names), highlight_idxs=[5, 12, 33], **FULL)]
    assert {"1995", "2002", "2023"} <= set(shown)


def test_highlighting_points_on_a_line(monkeypatch):
    draw("Line", basic(list("ABCDE")), highlight_idxs=[0, 4], highlight_color="#59C8FF")


def test_white_text_color_is_replaced_with_navy(monkeypatch):
    seen = []
    monkeypatch.setitem(charts.RENDERERS, "Bar", lambda df, s, txt_col: seen.append(txt_col) or (b"", 1))
    s = {"chart_type": "Bar"}
    charts.render(pd.DataFrame(), s, "#FFFFFF")
    charts.render(pd.DataFrame(), s, "#022E67")
    assert seen == ["#022E67", "#022E67"]


@pytest.mark.parametrize("orient", ["Horizontal", "Vertical"])
@pytest.mark.parametrize("labels", ["None", "Ends", "Length"])
def test_range_bars_track(monkeypatch, orient, labels):
    """A track is one full-scale bar behind each row (January to December for dates), under the range bars."""
    df = dio.sample_data("Range Bars").tail(4)
    kw = dict(value_kind="Date", rg_orient=orient, rg_labels=labels, rg_last_n=4, rg_label_pos="Above the bar")
    plain = drawn_axes(monkeypatch, "Range Bars", df, rg_track=False, **kw)
    ax = drawn_axes(monkeypatch, "Range Bars", df, rg_track=True, **kw)
    assert len(ax.patches) == len(plain.patches) + 4
    track = [p for p in ax.patches if matplotlib.colors.to_hex(p.get_facecolor()).upper() == "#59C8FF"]
    assert len(track) == 4 and all(p.get_alpha() == pytest.approx(0.3) for p in track)  # Light and see-through
    lo, hi = sorted(ax.get_ylim() if orient == "Vertical" else ax.get_xlim())
    assert lo <= 1 and hi >= 365  # The whole year
    assert all(p.get_zorder() < 2 for p in track)  # Under the range bars


@pytest.mark.parametrize("orient", ["Horizontal", "Vertical"])
@pytest.mark.parametrize("mode", ["One color", "Each year"])
def test_range_bars_normal_tick_and_dots(monkeypatch, orient, mode):
    df = pd.DataFrame({"Label": ["Dec.", "Jan."], "Start": [0.0, 0.5], "End": [26.0, 19.0], "Normal": [7.6, 7.0],
                       "Dot 1": [0.4, 12.5], "Dot 2": [10.3, 10.0], "Dot 3": [None, 13.5]})
    kw = dict(value_kind="Number", rg_orient=orient, rg_dot_mode=mode, rg_dot_years="2022, 2023, 2024", rg_labels="None")
    plain = drawn_axes(monkeypatch, "Range Bars", df[["Label", "Start", "End"]], **kw)
    ax = drawn_axes(monkeypatch, "Range Bars", df, rg_dot_labels="All", **kw)
    assert len(ax.lines) == len(plain.lines) + 2  # One tick per row
    dots = [c for c in ax.collections if c.get_offsets().shape[0] and c.get_zorder() == 5]
    assert sum(c.get_offsets().shape[0] for c in dots) == 5  # Blanks leave no dot
    assert len({tuple(c.get_facecolor()[0]) for c in dots}) == (3 if mode == "Each year" else 1)
    assert {t.get_text() for t in ax.texts} >= {"Normal 7.6", "Normal 7", "2022", "2023", "2024"}
    off = drawn_axes(monkeypatch, "Range Bars", df, rg_normal=False, rg_dot_labels="None", **kw)
    assert len(off.lines) == len(plain.lines) and not [t for t in off.texts if t.get_text().startswith("Normal")]


@pytest.mark.parametrize("size", [(1920, 1080), (1352, 648), (1744, 648)])
@pytest.mark.parametrize("pos", ["On the line", "Above the bar"])
def test_range_bar_labels_do_not_overlap(monkeypatch, size, pos):
    """Labels stay clear of each other and of the year dots: a row's "Normal" label of the year labels under the row
    above, and an end label of a dot at the record low or high (both reported on the live app)."""
    df = pd.DataFrame({"Label": ["Dec.", "Jan.", "Feb."], "Start": [0.0, 0.0, 0.0], "End": [26.1, 19.6, 25.6],
                       "Normal": [7.6, 7.0, 8.1], "Dot 1": [0.4, 12.5, 25.6], "Dot 2": [10.3, 10.0, 0.0],
                       "Dot 3": [1.4, 13.5, 11.0], "Dot 4": [8.2, 12.8, 3.7], "Dot 5": [7.9, 9.0, 8.0]})
    clashes = []
    real = charts._finish
    def finish(fig, ax, *a, **k):
        save = fig.savefig
        def check(*aa, **kk):
            r = fig.canvas.get_renderer()
            boxes = [(t.get_text(), t.get_window_extent(r)) for t in ax.texts if t.get_text()]
            clashes.extend((x[0], y[0]) for i, x in enumerate(boxes) for y in boxes[i + 1:] if x[1].overlaps(y[1]))
            for dots in (c for c in ax.collections if c.get_zorder() == 5):  # The year dots
                radius = math.sqrt(dots.get_sizes()[0]) / 2 * fig.dpi / 72
                for px, py in dots.get_offset_transform().transform(dots.get_offsets()):
                    dot = Bbox([[px - radius, py - radius], [px + radius, py + radius]])
                    clashes.extend(("dot", name) for name, box in boxes if box.overlaps(dot))
            return save(*aa, **kk)
        fig.savefig = check
        return real(fig, ax, *a, **k)
    monkeypatch.setattr(charts, "_finish", finish)
    draw("Range Bars", df, value_kind="Number", width=size[0], height=size[1], rg_labels="Ends", rg_label_pos=pos,
         rg_dot_years="2021, 2022, 2023, 2024, 2025", num_suffix='"', rg_avg_lines=False)
    assert clashes == []


@pytest.mark.parametrize("orient", ["Horizontal", "Vertical"])
def test_range_bars_with_a_zero_floor(monkeypatch, orient):
    """Rain and snow can't be negative: the axis starts at 0, and a least of 0 is labeled just clear of the axis line."""
    df = pd.DataFrame({"Label": ["Dec.", "Jan."], "Start": [0.0, 0.4], "End": [17.3, 34.4], "Normal": [5.1, 9.5],
                       "Dot 1": [0.0, 5.0], "Dot 2": [4.2, 11.8]})
    seen = {}
    real = charts._finish
    def finish(fig, ax, *a, **k):
        save = fig.savefig
        def grab(*aa, **kk):
            r = fig.canvas.get_renderer()
            seen["limits"] = ax.get_xlim() if orient == "Horizontal" else ax.get_ylim()
            seen["axis"] = ax.spines["left" if orient == "Horizontal" else "bottom"].get_window_extent(r)
            seen["boxes"] = {t.get_text(): t.get_window_extent(r) for t in ax.texts if t.get_text()}
            return save(*aa, **kk)
        fig.savefig = grab
        return real(fig, ax, *a, **k)
    monkeypatch.setattr(charts, "_finish", finish)
    draw("Range Bars", df, value_kind="Number", rg_orient=orient, rg_labels="Ends", rg_dot_years="2024, 2025",
         num_suffix='"', num_decimals="1", y_start_zero=True, rg_avg_lines=False, width=1352, height=648)  # A real size
    assert seen["limits"][0] == 0  # Not -5
    zero = seen["boxes"]['0.0"']
    axis = seen["axis"]
    if orient == "Horizontal":
        assert zero.x0 - axis.x1 >= 4  # Clear of the axis line (they touched before)
    else:
        assert zero.y0 - axis.y1 >= 4
    assert all(not a.overlaps(b) for i, (n1, a) in enumerate(seen["boxes"].items())
               for n2, b in list(seen["boxes"].items())[i + 1:])  # Nothing collides


BAND = pd.DataFrame({"Date": pd.date_range("2025-07-01", "2025-07-10"), "Actual High": [90, 95, 100, 88, 80, 82, 84, 86, 88, 90],
                     "Actual Low": [60, 62, 58, 50, 60, 61, 62, 63, 64, 65], "Normal High": [85.0] * 10, "Normal Low": [65.0] * 10,
                     "Record High": [95, 95, 99, 99, 99, 99, 99, 99, 99, 99], "Record Low": [55, 55, 55, 50, 50, 50, 50, 50, 50, 50]})


def band_fills(ax):
    return sorted((c for c in ax.collections if hasattr(c, "get_paths") and c.get_zorder() < 2), key=lambda c: c.get_zorder())


def test_climo_band_end_days_are_full_width(monkeypatch):
    """The first and last day of the record and normal bands are as wide as every other day."""
    import matplotlib.dates as mdates
    ax = drawn_axes(monkeypatch, "Record & Normal Band", BAND)
    first, last = mdates.date2num(BAND["Date"].iloc[0]), mdates.date2num(BAND["Date"].iloc[-1])
    fills = band_fills(ax)
    assert len(fills) == 3  # Warm record band, cool record band, normal range
    for f in fills:
        xs = [v[0] for p in f.get_paths() for v in p.vertices]
        assert min(xs) == pytest.approx(first - 0.5) and max(xs) == pytest.approx(last + 0.5)


def tick_labels(ax):
    ax.figure.canvas.draw()
    return [t.get_text() for t in ax.get_xticklabels() if t.get_text()]


def test_climo_band_date_label_spacing_and_format(monkeypatch):
    auto = tick_labels(drawn_axes(monkeypatch, "Record & Normal Band", BAND))
    daily = tick_labels(drawn_axes(monkeypatch, "Record & Normal Band", BAND, date_every="Every day"))
    assert len(auto) < 10 and len(daily) == 10 and daily[0] == "Jul 1"
    assert tick_labels(drawn_axes(monkeypatch, "Record & Normal Band", BAND, date_every="Every day",
                                  date_labels="Numeric (4/1)"))[:2] == ["7/1", "7/2"]
    assert tick_labels(drawn_axes(monkeypatch, "Record & Normal Band", BAND, date_every="Every 2nd day",
                                  date_labels="Day numbers"))[:3] == ["1", "3", "5"]
    year = BAND.copy().iloc[[0]].reindex(pd.date_range("2025-01-01", "2025-12-31").to_series().reset_index(drop=True).index)
    long = pd.DataFrame({"Date": pd.date_range("2025-01-01", "2025-12-31")}).assign(
        **{c: 50.0 for c in BAND.columns if c != "Date"})
    assert tick_labels(drawn_axes(monkeypatch, "Record & Normal Band", long))[:2] == ["Jan", "Feb"]  # Auto: months still
    assert len(tick_labels(drawn_axes(monkeypatch, "Record & Normal Band", long, date_every="Every 2 weeks"))) > 20


def test_climo_band_opacity_and_record_lines(monkeypatch):
    ax = drawn_axes(monkeypatch, "Record & Normal Band", BAND, rb_band_alpha=0.3, rb_normal_alpha=0.8)
    warm, cool, normal = band_fills(ax)
    assert warm.get_alpha() == pytest.approx(0.3) and cool.get_alpha() == pytest.approx(0.3)
    assert normal.get_alpha() == pytest.approx(0.8)
    # Record bands off, record lines kept and made thicker: just the normal range and the two lines
    ax = drawn_axes(monkeypatch, "Record & Normal Band", BAND, rb_show_record_bands=False, rb_record_line_w=4.0)
    assert len(band_fills(ax)) == 1
    lines = [l for l in ax.lines if l.get_zorder() == 1.7]
    assert len(lines) == 2 and all(l.get_linewidth() == pytest.approx(4.0) for l in lines)
    ax = drawn_axes(monkeypatch, "Record & Normal Band", BAND, rb_show_record_bands=False, rb_record_lines=False)
    assert len(band_fills(ax)) == 1 and not [l for l in ax.lines if l.get_zorder() == 1.7]
    ax = drawn_axes(monkeypatch, "Record & Normal Band", BAND, rb_band_style="Simple")  # Record lines work here too
    assert len([l for l in ax.lines if l.get_zorder() == 1.7]) == 2 and len(band_fills(ax)) == 2


def test_climo_band_ties_are_marked_and_counted(monkeypatch):
    """A day that ties the record counts and is marked, like a new record, and the call-out says how many tied."""
    ax = drawn_axes(monkeypatch, "Record & Normal Band", BAND, rb_mark_records=True, rb_callout=True)
    marks = [c for c in ax.collections if c.get_zorder() == 5]
    assert sum(c.get_offsets().shape[0] for c in marks) == 3  # A tied high, a new high and a tied low
    assert [t.get_text() for t in ax.texts] == ["2 record highs (1 tied) · 1 record low (1 tied)"]
    assert charts.record_text(1, 0) == "1 record high" and charts.record_text(0, 0) == "No records set"


def test_year_dots_are_not_clipped_at_the_axis(monkeypatch):
    """A dot sitting exactly on the axis floor (0 inches of snow) is drawn whole, not cut in half."""
    df = pd.DataFrame({"Label": ["Dec."], "Start": [0.0], "End": [17.3], "Dot 1": [0.0], "Dot 2": [5.0]})
    ax = drawn_axes(monkeypatch, "Range Bars", df, value_kind="Number", y_start_zero=True, rg_dot_years="2024, 2025")
    dots = [c for c in ax.collections if c.get_zorder() == 5]
    assert dots and all(not c.get_clip_on() for c in dots)


HOURS = pd.DataFrame({"Label": [f"{h} AM" for h in range(2, 8)], "Value 1": [52, 50, 49, 48, 50, 55], "Value 2": [None] * 6})


def label_colors(ax):
    return {int(round(t.get_loc())): t.label1.get_color() for t in ax.xaxis.get_major_ticks() if t.label1.get_text()}


def test_strip_under_only_the_chosen_labels(monkeypatch):
    ax = drawn_axes(monkeypatch, "Bar", HOURS, x_label_strip="Only chosen labels", strip_idxs=[2, 3])
    [strip] = strips(ax)  # Neighbors share one strip, centered on their slots
    assert (strip.get_x(), strip.get_width()) == (1.5, 2)
    colors = label_colors(ax)
    assert colors[2] == colors[3] == "#FFFFFF" and colors[0] == colors[5] == "#022E67"
    assert ax.spines['bottom'].get_visible()  # The axis line stays
    apart = drawn_axes(monkeypatch, "Bar", HOURS, x_label_strip="Only chosen labels", strip_idxs=[0, 4])
    assert len(strips(apart)) == 2


def test_chosen_labels_are_never_skipped(monkeypatch):
    df = pd.DataFrame({"Label": [f"{h} AM" for h in range(1, 25)], "Value 1": list(range(24)), "Value 2": [None] * 24})
    ax = drawn_axes(monkeypatch, "Bar", df, x_label_strip="Only chosen labels", strip_idxs=[7], x_sz=60, width=900)
    assert 7 in label_colors(ax)


def test_chosen_strip_with_no_labels_or_a_horizontal_chart_draws_nothing(monkeypatch):
    assert not strips(drawn_axes(monkeypatch, "Bar", HOURS, x_label_strip="Only chosen labels", strip_idxs=[]))
    assert not strips(drawn_axes(monkeypatch, "Bar", HOURS, x_label_strip="Only chosen labels", strip_idxs=[1],
                                 bar_orient="Horizontal"))


def test_older_callers_can_still_pass_the_strip_as_true_or_false(monkeypatch):
    assert strips(drawn_axes(monkeypatch, "Bar", HOURS, x_label_strip=None, x_label_band=True))
    assert not strips(drawn_axes(monkeypatch, "Bar", HOURS, x_label_strip=None, x_label_band=False))


def test_two_line_labels(monkeypatch):
    split = drawn_axes(monkeypatch, "Bar", HOURS, x_label_split="Split at the first space", width=1744)
    assert [t.get_text() for t in split.get_xticklabels()][:2] == ["2\nAM", "3\nAM"]
    plain = drawn_axes(monkeypatch, "Bar", HOURS, x_label_split="Off", width=1744)
    assert [t.get_text() for t in plain.get_xticklabels()][:2] == ["2 AM", "3 AM"]
    one_word = pd.DataFrame({"Label": ["Mon", "Tue"], "Value 1": [1, 2], "Value 2": [None] * 2})
    assert [t.get_text() for t in drawn_axes(monkeypatch, "Bar", one_word,
                                             x_label_split="Split at the first space").get_xticklabels()] == ["Mon", "Tue"]


@pytest.mark.parametrize("orient", ["Vertical", "Horizontal"])
def test_hiding_the_value_axis(monkeypatch, orient):
    ax = drawn_axes(monkeypatch, "Bar", HOURS, bar_orient=orient, y_show=False)
    value, side, other = (ax.xaxis, "bottom", ax.yaxis) if orient == "Horizontal" else (ax.yaxis, "left", ax.xaxis)
    assert not any(t.label1.get_visible() for t in value.get_major_ticks())
    assert not ax.spines[side].get_visible()
    assert any(t.label1.get_visible() for t in other.get_major_ticks())  # The category labels stay
    shown = drawn_axes(monkeypatch, "Bar", HOURS, bar_orient=orient, y_show=True)
    assert (shown.xaxis if orient == "Horizontal" else shown.yaxis).get_major_ticks()[0].label1.get_visible()


def test_note_sits_in_its_own_row_above_the_plot(monkeypatch):
    ax = drawn_axes(monkeypatch, "Bar", HOURS, note_text="AVG. LOW: 48°", note_sz=40)
    [note] = [t for t in ax.figure.texts if t.get_text() == "AVG. LOW: 48°"]
    renderer = FigureCanvasAgg(ax.figure).get_renderer()  # (the figure is closed once drawn)
    assert note.get_window_extent(renderer).y0 > ax.get_window_extent(renderer).y1  # Clear of the plot and the bars
    assert note.get_color() == "#022E67"
    assert not drawn_axes(monkeypatch, "Bar", HOURS, note_text="   ").figure.texts


@pytest.mark.parametrize("ct", dio.CHART_TYPES)
def test_note_and_hidden_axis_work_on_every_chart(monkeypatch, ct):
    png = draw(ct, dio.sample_data(dio.schema_key(ct)), note_text="NOTE", y_show=False)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def legend_of(ct, **kw):
    df = dio.sample_data(dio.schema_key(ct))
    if ct == "Range Bars":  # The sample has no Normal or year dots, which is what a key is for
        df = df.assign(Normal=df["Start"], **{"Dot 1": df["Start"], "Dot 2": df["End"]})
    return df, dict(dict(BASE, width=1744), chart_type=ct, rg_dot_years="2025, 2024", **kw)


@pytest.mark.parametrize("ct", ["Record & Normal Band", "Running Total vs Normal", "Range Bars"])
def test_presets_have_a_legend_png(ct):
    df, s = legend_of(ct, value_kind="Date" if ct == "Range Bars" else "Number")
    labels = [i["label"] for i in charts.legend_items(df, s)]
    assert len(labels) >= 2 and len(set(labels)) == len(labels)
    png = charts.render_legend(df, s, "#022E67")
    img = Image.open(io.BytesIO(png))
    assert img.mode == "RGBA" and img.getchannel("A").getextrema()[0] == 0  # Transparent around the entries
    assert img.height < 160 and img.width > 300  # One or two rows (the climate band has the most entries), as wide as its content


def test_legend_wording_can_be_changed_and_blank_means_default():
    df, s = legend_of("Running Total vs Normal", leg_rt_norm="Average", leg_rt_obs="   ")
    by_id = {i["id"]: i for i in charts.legend_items(df, s)}
    assert by_id["rt_norm"]["label"] == "Average" and by_id["rt_norm"]["default"] == "Normal"
    assert by_id["rt_obs"]["label"] == "This year"


def test_legend_entries_follow_the_chart_settings():
    df, s = legend_of("Record & Normal Band", rb_show_record_bands=False, rb_record_lines=False, rb_mark_records=False,
                      rb_style="Lines")
    assert [i["id"] for i in charts.legend_items(df, s)] == ["rb_normal_band", "rb_high", "rb_low"]
    _, s = legend_of("Record & Normal Band", rb_band_style="Simple", rb_style="Bars")
    ids = [i["id"] for i in charts.legend_items(df, s)]
    assert "rb_record_band" in ids and "rb_bars" in ids and "rb_rec_high_band" not in ids


def test_legend_for_two_series_and_none_for_one():
    df = pd.DataFrame({"Label": ["Mon", "Tue"], "Value 1": [1, 2], "Value 2": [2, 1]})
    s = dict(BASE, chart_type="Bar", show_v2=True)
    assert [i["label"] for i in charts.legend_items(df, s)] == ["Series 1", "Series 2"]
    assert charts.legend_items(df, dict(s, show_v2=False)) == [] and charts.render_legend(df, dict(s, show_v2=False), "#022E67") is None


def test_long_legends_wrap_onto_more_rows():
    df, s = legend_of("Record & Normal Band", width=900)
    wide = Image.open(io.BytesIO(charts.render_legend(df, dict(s, width=3000), "#022E67")))
    wrapped = Image.open(io.BytesIO(charts.render_legend(df, s, "#022E67")))
    assert wrapped.width <= 900 and wrapped.height > wide.height * 1.5 and wide.width > 900
    tiny = Image.open(io.BytesIO(charts.render_legend(df, dict(s, width=100), "#022E67")))
    assert tiny.height > wrapped.height  # Never narrower than its widest entry, one entry per row at worst


def test_legend_uses_gradient_and_translucent_swatches():
    df, s = legend_of("Range Bars", value_kind="Date", rg_color=BLUE_GRAD)
    assert charts.render_legend(df, s, "#022E67")[:4] == b"\x89PNG"
    df, s = legend_of("Record & Normal Band", rb_band_alpha=0.3, rb_normal_alpha=0.3)
    assert {i["alpha"] for i in charts.legend_items(df, s) if i["kind"] == "band"} == {0.3}
