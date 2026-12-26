"""Chart rendering (matplotlib -> transparent PNG). No Streamlit here."""
import hashlib
import io
import math
import os
import re
import tempfile
from functools import lru_cache

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.ticker as mticker
import matplotlib.font_manager as fm
import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.patches import Rectangle
from matplotlib.ticker import FixedLocator, MaxNLocator

from data_io import DATE_REF_YEAR, format_number, round_day
from iem import ordinal, rank_of, record_counts
from palette import PALETTE, TEXT_COLORS, contrast_text, gradient_stops, solid
import motion

HERE = os.path.dirname(os.path.abspath(__file__))
GRID_STYLES = {"Solid": "-", "Dashed": "--", "Dotted": ":"}
MARKERS = {"Circle": "o", "Square": "s", "Triangle": "^", "Diamond": "D"}
MAX_Y_TICKS = 50
STRIP_COLOR, STRIP_TEXT = PALETTE["WI Navy"], PALETTE["White"]  # The X axis label strip
MAX_YEAR_LABELS = 25  # Year Ranking: label every year only up to this many bars


# Proxima Nova weights by what the text is: Extrabold for key data (value labels, call-outs), Semibold for both axes
# (X axis names and Y axis numbers), matching the graphs made in Max
FONT_FILES = {"data": "proximanova-extrabold.ttf", "label": "proximanova-semibold.ttf", "support": "proximanova-semibold.ttf"}
# Axis text is Semibold with bold formatting added, as Max does it: an outline as thick as this fraction of the font
# size thickens the strokes (sized so Semibold's stems match the Max graphics, a little under real Bold's)
AXIS_BOLD = 0.02
FALLBACK_WEIGHTS = {"data": "bold", "label": "bold", "support": "normal"}


def _proportional_copy(path):
    """Path to a copy of the font without its Apple (AAT) layout tables, so the digits are proportional.

    These Proxima Nova files carry an AAT `morx` table that makes matplotlib's text shaping pick tabular figures
    (every digit as wide as a 0), which leaves a wide gap after each 1. Max uses the plain proportional figures, so
    the copy drops those tables. It's cached in the temp folder under the same file name; the original is returned if
    anything goes wrong.
    """
    try:
        stat = os.stat(path)
        key = hashlib.md5(f"{path}{stat.st_mtime_ns}{stat.st_size}".encode()).hexdigest()[:10]
        folder = os.path.join(tempfile.gettempdir(), "graph-maker-fonts", key)
        copy = os.path.join(folder, os.path.basename(path))
        if not os.path.isfile(copy):
            from fontTools.ttLib import TTFont
            font = TTFont(path)
            for tag in ("morx", "feat", "prop", "bsln"):
                if tag in font: del font[tag]
            os.makedirs(folder, exist_ok=True)
            tmp = f"{copy}.{os.getpid()}.tmp"
            font.save(tmp)
            os.replace(tmp, copy)
        return copy
    except Exception:
        return path


def _font_file(name):
    """Path to a font file in the fonts folder; None if it's missing."""
    path = os.path.join(HERE, "fonts", name)
    return _proportional_copy(path) if os.path.isfile(path) else None


@lru_cache(maxsize=1)
def load_fonts():
    """Return ({role: FontProperties}, using_fallback). FontProperties doesn't check the file, so check it here."""
    paths = {role: _font_file(name) for role, name in FONT_FILES.items()}
    if all(paths.values()):
        return {role: fm.FontProperties(fname=p) for role, p in paths.items()}, False
    return {role: fm.FontProperties(family='sans-serif', weight=w) for role, w in FALLBACK_WEIGHTS.items()}, True


def _font(role):
    return load_fonts()[0][role]


def y_limits(values, start_zero):
    """Axis range covering all values (positive or negative) with headroom for data labels."""
    values = [v for v in values if pd.notna(v)]
    lo, hi = (min(values), max(values)) if values else (0.0, 10.0)
    if start_zero: lo, hi = min(lo, 0.0), max(hi, 0.0)
    span = (hi - lo) or max(abs(hi), 1.0)
    top = hi + span * (0.25 if hi > 0 else 0.1)
    bottom = 0.0 if (start_zero and lo == 0) else lo - span * (0.25 if lo < 0 else 0.1)
    return bottom, top


def _axis_range(lo, hi, s):
    """The value axis range: the automatic one, with either end replaced by the Y minimum / maximum setting when set.
    Ignored for dates (day numbers) and when the result wouldn't have a minimum below its maximum."""
    if _is_dates(s):
        return lo, hi
    new_lo, new_hi = s.get('y_min'), s.get('y_max')
    new_lo, new_hi = lo if new_lo is None else new_lo, hi if new_hi is None else new_hi
    return (new_lo, new_hi) if new_lo < new_hi else (lo, hi)


def nice_step(lo, hi, max_ticks=10):
    """Smallest round interval (1, 2, 2.5, 5 x 10^n) that gives at most `max_ticks` ticks."""
    span = abs(hi - lo) or 1.0
    raw = span / max_ticks
    mag = 10 ** math.floor(math.log10(raw))
    return next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)


DAY_STEPS = (1, 2, 5, 7, 14, 30, 61, 91)  # Round intervals when the values are dates


def _is_dates(s):
    return s.get('value_kind') == "Date"


def _date_ticks(lo, hi, step):
    """Day-of-year tick positions on calendar-friendly dates: month starts, the 1st and 15th, or weekly."""
    from datetime import date, timedelta
    ref = date(DATE_REF_YEAR, 1, 1)
    keep = {91: lambda d: d.day == 1 and d.month in (1, 4, 7, 10), 61: lambda d: d.day == 1 and d.month % 2 == 1,
            30: lambda d: d.day == 1, 14: lambda d: d.day in (1, 15), 7: lambda d: d.day in (1, 8, 15, 22)}.get(step)
    ticks = []
    for doy in range(math.ceil(lo), math.floor(hi) + 1):
        d = ref + timedelta(days=doy - 1)
        if (keep(d) if keep else doy % step == 0):
            ticks.append(doy)
    return ticks


def _start_zero(s):
    """Force the axis to 0 only for real numbers; day-of-year values have no meaningful zero."""
    return s['y_start_zero'] and not _is_dates(s)


# --- Shared styling ---

def _new_figure(s):
    fig, ax = plt.subplots(figsize=(s['width'] / 100, s['height'] / 100), dpi=100)
    fig.patch.set_alpha(0)
    ax.set_facecolor('none')
    return fig, ax


def _label_kw(s, txt_col):
    return dict(color=txt_col, fontproperties=_font("data"), fontsize=s['value_sz'])


def _style_y(ax, s, txt_col, y_lo, y_hi, axis="y"):
    """Range, interval (widened if it would draw too many ticks) and number format of the value axis, which is Y,
    or X for horizontal charts. Returns the interval used."""
    (ax.set_ylim if axis == "y" else ax.set_xlim)(y_lo, y_hi)
    value_axis = ax.yaxis if axis == "y" else ax.xaxis
    if s['y_auto'] and _is_dates(s):
        y_step = next((d for d in DAY_STEPS if d >= (y_hi - y_lo) / 10), DAY_STEPS[-1])
    else:
        y_step = nice_step(y_lo, y_hi) if s['y_auto'] else max(s['y_step'], (y_hi - y_lo) / MAX_Y_TICKS)
    ticks = _date_ticks(y_lo, y_hi, y_step) if s['y_auto'] and _is_dates(s) else []
    value_axis.set_major_locator(FixedLocator(ticks) if len(ticks) >= 2 else plt.MultipleLocator(y_step))
    # Whole-number intervals get whole-number labels (10, not 10.00) whatever the data-label decimals are
    axis_s = dict(s, num_decimals="0") if float(y_step).is_integer() and s['num_decimals'] != "Auto" else s
    value_axis.set_major_formatter(plt.FuncFormatter(lambda v, _: format_number(v, axis_s, units=s['axis_units'])))
    ax.tick_params(axis=axis, colors=txt_col, width=3, length=8, zorder=4)
    return y_step


MIN_SHRINK = 0.6  # Category names are never shrunk below this fraction of the X label size
_SEQUENCE_LABEL = re.compile(r"\s*[-+−$]?[\d.,]+[%°\"]?\s*")


def _is_sequence_label(text):
    """Years and plain numbers: labels that can be skipped (1990, 1992, …) without losing a name."""
    return _year_of(text) is not None or bool(_SEQUENCE_LABEL.fullmatch(str(text)))


def _label_extent(renderer, text, size, rot):
    """Horizontal pixels a label takes up (all its lines, allowing for rotation)."""
    fp = _font('label').copy()
    fp.set_size(size)
    measure = lambda t: renderer.get_text_width_height_descent(t, fp, False)
    lines = str(text).split("\n")
    width = max(measure(line)[0] for line in lines)
    height = measure("Hg")[1] * 1.2 * len(lines)
    angle = math.radians(rot)
    if abs(math.sin(angle)) > 0.26:  # Tilted past about 15 degrees, neighbors only need their line height apart
        return height / abs(math.sin(angle))
    return width * abs(math.cos(angle)) + height * abs(math.sin(angle))


def _wrap_label(renderer, text, size):
    """The label on two lines, split after a space or "/" where the longer line is shortest (or unchanged)."""
    text = str(text)
    best = None
    for m in re.finditer(r"[ /]", text):
        first, second = text[:m.end()].rstrip(), text[m.end():].lstrip()
        if first and second:
            width = max(_label_extent(renderer, first, size, 0), _label_extent(renderer, second, size, 0))
            if best is None or width < best[0]:
                best = (width, f"{first}\n{second}")
    return best[1] if best else text


def _fit_labels(fig, ax, s, labels, keep, thin):
    """Make the category labels of a vertical chart fit their slots; returns the font size to use for them.

    A label too wide for its slot is wrapped onto two lines (unless labels are rotated). Names that still don't
    fit are shrunk, down to MIN_SHRINK of the size; years and numbers are skipped evenly instead (and so are names
    that can't fit even when shrunk), but only when `thin` (the X Axis Labels choice is Auto). Labels in `keep`
    (highlighted bars) always stay.
    """
    renderer = fig.canvas.get_renderer()
    n, size, rot = len(labels), s['x_sz'], s['x_rot']
    shown = sorted({int(round(t)) for t in ax.get_xticks() if 0 <= round(t) < n and abs(t - round(t)) < 1e-6})
    if not shown:
        return size
    lo, hi = ax.get_xlim()
    axes_width = ax.get_window_extent(renderer).width
    slot = axes_width / abs(hi - lo)
    gaps = sorted(b - a for a, b in zip(shown, shown[1:]))
    step = gaps[len(gaps) // 2] if gaps else 1
    pad = size * 0.4 * fig.dpi / 72
    texts = {i: str(labels[i]) for i in shown}
    keep = {k for k in keep if 0 <= k < n}
    if rot == 0:
        texts = {i: _wrap_label(renderer, t, size) if _label_extent(renderer, t, size, rot) + pad > slot * step else t
                 for i, t in texts.items()}

    def collide(sz):
        """Whether neighboring labels touch, with those at the ends nudged inside the axes (as the strip does)."""
        boxes = []
        for i in shown:
            width = _label_extent(renderer, texts[i], sz, rot)
            left = min(max((i - min(lo, hi)) * slot - width / 2, 0), max(axes_width - width, 0))
            boxes.append((left, left + width))
        return any(a[1] + pad > b[0] for a, b in zip(boxes, boxes[1:]))

    names = not all(_is_sequence_label(labels[i]) for i in shown)
    scale = 1.0
    while collide(size * scale):
        if names and scale > MIN_SHRINK:
            scale = max(MIN_SHRINK, scale * 0.94)
        elif thin and len(shown) > 1:
            step *= 2  # Skip every other label
            fewer = _make_room(set(shown[::2]), keep, step)
            if fewer == shown:  # Only the labels that must stay are left
                break
            shown = fewer
        else:
            break
    ax.set_xticks(shown)
    ax.set_xticklabels([texts.get(i, str(labels[i])) for i in shown])
    ax.set_xlim(lo, hi)
    return size * scale


def _finish(fig, ax, s, txt_col, y_lo, y_hi, zero_line=True, horizontal=False, fit_labels=None):
    """Fonts, spines, zero line and gridlines shared by every chart; returns PNG bytes.

    The "X axis label" settings style the category labels and the "Y axis value" settings the numbers, so on a
    horizontal chart (values along the bottom) they swap axes. Rotation applies to vertical charts only.
    `fit_labels` ({labels, keep, thin}, for vertical charts with one slot per category) wraps, shrinks or skips
    category labels that would overlap.
    """
    x_size = s['x_sz']
    note = str(s.get('note_text') or "").strip()
    note_top = 1.0
    if note:  # A row above the plot for the note, so it never sits on a bar
        txt = fig.text(0, 1, note, fontproperties=_font('data'), fontsize=s['note_sz'], color=txt_col, va='top',
                       ha='left')
        fig_px = fig.get_figheight() * fig.dpi
        note_px = txt.get_window_extent(fig.canvas.get_renderer()).height
        note_top = 1 - (note_px * 1.5 + 10) / fig_px
        txt.set_position((0, 1 - 10 / fig_px))
    def layout():
        fig.tight_layout(rect=(0, 0, 1, note_top))
        if s.get('_pos'): ax.set_position(s['_pos'])  # A video holds the finished chart's plot area in every frame
    value_side = 'bottom' if horizontal else 'left'

    def style_ticks():
        ax.tick_params(axis='y' if horizontal else 'x', colors=txt_col, width=3, length=8, zorder=4)
        values, categories = (ax.get_xticklabels(), ax.get_yticklabels()) if horizontal else (ax.get_yticklabels(), ax.get_xticklabels())
        for tick in values:
            tick.set_fontproperties(_font('support')); tick.set_fontsize(s['y_sz']); tick.set_color(txt_col)
        for tick in categories:
            tick.set_fontproperties(_font('label')); tick.set_fontsize(x_size); tick.set_color(txt_col)
            if not horizontal: tick.set_rotation(s['x_rot'])

    style_ticks()
    if not s.get('y_show', True):  # No numbers or tick marks on the value axis (the values are on the bars)
        if horizontal: ax.tick_params(axis='x', which='both', length=0, labelbottom=False)
        else: ax.tick_params(axis='y', which='both', length=0, labelleft=False)
        ax.spines[value_side].set_visible(False)
    if fit_labels and not horizontal:
        layout()  # The axes' final width decides how much room each label has
        x_size = _fit_labels(fig, ax, s, **fit_labels)
        style_ticks()
    ax.spines['top'].set_visible(False)
    ax.spines['right'].set_visible(False)
    for side in ['left', 'bottom']:  # (a hidden value axis stays hidden)
        ax.spines[side].set_linewidth(4); ax.spines[side].set_color(txt_col); ax.spines[side].set_zorder(4)
    if zero_line and y_lo < 0 < y_hi:  # Baseline when the data crosses zero
        (ax.axvline if horizontal else ax.axhline)(0, color=txt_col, linewidth=2, zorder=4)
    if s['grid_show']:
        ax.grid(True, axis='x' if horizontal else 'y', color=s['grid_color'], alpha=s['grid_alpha'], linewidth=s['grid_width'],
                linestyle=GRID_STYLES[s['grid_style']], zorder=1)
    ax.set_axisbelow(True)
    mode = _strip_mode(s) if not horizontal else "None"
    chosen = _chosen_strip(s)
    if mode == "Only chosen labels" and not chosen: mode = "None"
    if mode == "Only chosen labels" and s['chart_type'] not in ("Bar", "Line"): mode = "All labels"
    if mode == "All labels":  # White category labels centered in a WI Navy strip under the plot
        pad_pt = x_size * 0.45
        ax.tick_params(axis='x', which='both', length=0, pad=pad_pt, labelcolor=STRIP_TEXT)
        ax.spines['bottom'].set_visible(False)
    elif mode == "Only chosen labels":  # The axis line stays; the strip and white labels are under the chosen slots
        pad_pt = x_size * 0.45
        ax.tick_params(axis='x', which='both', length=0, pad=pad_pt)
    layout()
    if mode == "All labels":
        _label_strip(fig, ax, pad_pt)
    elif mode == "Only chosen labels":
        _label_strip(fig, ax, pad_pt, chosen)
        for t in ax.xaxis.get_major_ticks():
            if abs(t.get_loc() - round(t.get_loc())) < 1e-6 and int(round(t.get_loc())) in chosen:
                t.label1.set_color(STRIP_TEXT)
    if note:
        txt.set_position((ax.get_position().x0, txt.get_position()[1]))
    for tick in ax.get_xticklabels() + ax.get_yticklabels():  # Bold formatting on the axis text
        tick.set_path_effects([pe.withStroke(linewidth=AXIS_BOLD * tick.get_fontsize(), foreground=tick.get_color())])
    if s.get('_pos_out') is not None:
        s['_pos_out'].append(tuple(ax.get_position().bounds))
    anim = s.get('_anim')
    if anim and anim['style'] == "Wipe":  # Everything drawn on the plot is uncovered from left to right
        clip = Rectangle((0, 0), anim['p'], 1, transform=ax.transAxes)
        for art in [*ax.patches, *ax.lines, *ax.collections, *ax.texts, *ax.images]:
            if art.get_gid() == "strip": continue
            art.set_clip_path(clip); art.set_clip_on(True)
    buf = io.BytesIO()
    if s.get('_raw'):  # A video frame: raw RGBA on solid white, as it sits on the white panel
        fig.patch.set_alpha(1); fig.patch.set_facecolor("white")
        fig.savefig(buf, format="rgba", facecolor="white", transparent=False)
    else:
        fig.savefig(buf, format="png", transparent=True)
    plt.close(fig)
    return buf.getvalue()


def _strip_mode(s):
    """"All labels", "None" or "Only chosen labels"; older callers passed True/False as x_label_band."""
    mode = s.get('x_label_strip')
    if mode is None:
        mode = "All labels" if s.get('x_label_band') else "None"
    return mode


def _chosen_strip(s):
    """The category positions that get a strip when the strip is for chosen labels only (Bar and Line charts)."""
    if _strip_mode(s) != "Only chosen labels" or s['chart_type'] not in ("Bar", "Line"):
        return []
    return sorted({i for i in s.get('strip_idxs', []) if isinstance(i, int) and not isinstance(i, bool) and i >= 0})


def _split_label(text):
    """"2 AM" on two lines ("2" over "AM"): split at the first space."""
    return re.sub(r"\s+", "\n", str(text).strip(), count=1)


def _label_strip(fig, ax, pad_pt, chosen=None):
    """The WI Navy strip behind the X axis labels: as tall as the tallest label (rotated ones too) plus padding.
    `chosen` (category positions) limits it to those slots, as on the Max graphics with a strip under only some days."""
    renderer = fig.canvas.get_renderer()
    lo, hi = sorted(ax.get_xlim())
    shown = [t.label1 for t in ax.xaxis.get_major_ticks()
             if lo <= t.get_loc() <= hi and t.label1.get_visible() and t.label1.get_text()]
    pad_px = pad_pt * fig.dpi / 72
    band_px = max((t.get_window_extent(renderer).height for t in shown), default=0) + 2 * pad_px
    if ax.get_window_extent(renderer).y0 < band_px + 4:  # Make room at the bottom of the image
        fig.subplots_adjust(bottom=(band_px + 4) / (fig.get_figheight() * fig.dpi))
    box = ax.get_window_extent(renderer)
    for t in shown:  # A label at the very end of the axis (e.g. "Jan" on a date axis) moves inside the strip
        ext = t.get_window_extent(renderer)
        if ext.x0 < box.x0: t.set_horizontalalignment('left')
        elif ext.x1 > box.x1: t.set_horizontalalignment('right')
    frac = band_px / box.height
    if chosen is None:
        spans = [(0, 1, ax.transAxes)]
    else:  # One strip per run of neighboring categories, in data units across and axes units down
        runs, start = [], None
        for i in chosen:
            if start is not None and i == prev + 1:
                prev = i
                continue
            if start is not None: runs.append((start, prev))
            start = prev = i
        if start is not None: runs.append((start, prev))
        spans = [(a - 0.5, b - a + 1, ax.get_xaxis_transform()) for a, b in runs]
    for left, width, tf in spans:
        ax.add_patch(Rectangle((left, -frac), width, frac, transform=tf, clip_on=False, color=STRIP_COLOR,
                               linewidth=0, zorder=0.2, gid="strip"))


DATE_EVERY = {"Every day": 1, "Every 2nd day": 2, "Every 3rd day": 3, "Every 5th day": 5, "Every week": 7,
              "Every 2 weeks": 14}


def _date_axis(ax, dates, s):
    """Readable date ticks: months for long spans, a handful of days for short ones (per the Date labels and Date
    label spacing settings)."""
    span = (dates.max() - dates.min()).days if len(dates) else 0
    mode, every = s['date_labels'], DATE_EVERY.get(s['date_every'])
    if mode == "Auto":
        mode = "Month names" if span > 62 and not every else "Month + day"
    if mode == "Month names" and not every:
        ax.xaxis.set_major_locator(mdates.MonthLocator())
        fmt = lambda d: f"{d:%b}"
    else:
        step = every or max(1, -(-span // 8))  # About 8 labels unless the spacing is chosen
        if every or span > 8:  # Every Nth day counting from the first date, not from the edge of the axis
            ticks = pd.date_range(dates.min().normalize(), dates.max(), freq=f"{step}D")
            ax.xaxis.set_major_locator(mticker.FixedLocator(mdates.date2num(ticks)))
        else:
            ax.xaxis.set_major_locator(mdates.DayLocator())
        fmts = {"Day numbers": lambda d: str(d.day), "Numeric (4/1)": lambda d: f"{d.month}/{d.day}"}
        fmt = fmts.get(mode, lambda d: f"{d:%b} {d.day}")
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: fmt(mdates.num2date(x))))
    if len(dates):
        pad = pd.Timedelta(days=0.6)  # Room for the half-day each end day's band extends past its date
        ax.set_xlim(dates.min() - pad, dates.max() + pad)


def _callout(ax, text, xy, s, txt_col, ha="center", offset=(0, 30), va="bottom", alpha=1.0):
    ax.annotate(text, xy=xy, xytext=offset, textcoords="offset points", ha=ha, va=va, zorder=6, alpha=alpha,
                **_label_kw(s, txt_col))


def _categories(ax, labels, shown, horizontal):
    """Category labels at positions 0..n-1; horizontal charts list them top to bottom in table order."""
    n = len(labels)
    if horizontal:
        ax.set_yticks(shown)
        ax.set_yticklabels([labels[i] for i in shown])
        if n: ax.set_ylim(n - 0.4, -0.6)
    else:
        ax.set_xticks(shown)
        ax.set_xticklabels([labels[i] for i in shown])
        if n: ax.set_xlim(-0.6, n - 0.4)


def _paint_gradients(ax, patches, colors, horizontal):
    """Fill bars whose color is a gradient, from its first color at the bar's value end to its second at the base.

    Bars are drawn with solid colors first; a gradient image clipped to each bar then covers it.
    """
    ramp = np.linspace(0, 1, 256)
    for p, c in zip(patches, colors):
        stops = gradient_stops(c)
        x0, y0, w, h = p.get_x(), p.get_y(), p.get_width(), p.get_height()
        if not stops or not all(np.isfinite([x0, y0, w, h])) or w == 0 or h == 0: continue
        # Base (y0 or x0) to value end (y0 + h or x0 + w); flipped extents handle bars below zero
        img = ramp[None, :] if horizontal else ramp[:, None]
        im = ax.imshow(img, cmap=LinearSegmentedColormap.from_list("bar", [stops[1], stops[0]]), aspect="auto",
                       origin="lower", extent=(x0, x0 + w, y0, y0 + h), interpolation="bilinear",
                       zorder=p.get_zorder())
        im.set_clip_path(p)


def _bar(ax, horizontal, pos, length, colors, thick, base=None, zorder=2):
    """Bars (vertical or horizontal) in palette colors or gradients; returns the BarContainer."""
    kw = dict(color=[solid(c) for c in colors], zorder=zorder)
    if horizontal:
        bars = ax.barh(pos, length, height=thick, left=base, **kw)
    else:
        bars = ax.bar(pos, length, width=thick, bottom=base, **kw)
    _paint_gradients(ax, bars.patches, colors, horizontal)
    return bars


def _bar_labels(ax, patches, texts, colors, s, txt_col, horizontal, span):
    """Value labels past each bar's end, or inside it near the end ("Inside" position) in White or WI Navy,
    whichever reads better on the bar. Bars too short for their label get it past the end instead."""
    axis_px = (s['width'] if horizontal else s['height']) * 0.8  # Rough length of the value axis in pixels
    per_px = span / axis_px
    for p, text, c in zip(patches, texts, colors):
        if horizontal:
            pos, start, length = p.get_y() + p.get_height() / 2, p.get_x(), p.get_width()
            text_px = len(text) * s['value_sz'] * 0.62 * 100 / 72
        else:
            pos, start, length = p.get_x() + p.get_width() / 2, p.get_y(), p.get_height()
            text_px = s['value_sz'] * 1.2 * 100 / 72
        if not np.isfinite(length): continue
        end, sign = start + length, 1 if length >= 0 else -1
        pad = per_px * 10
        inside = s.get('value_pos') == "Inside" and abs(length) >= text_px * per_px + 2 * pad
        v = end - sign * pad if inside else end + sign * span * 0.02
        out = sign if not inside else -sign  # Which way the text runs from its anchor
        kw = dict(zorder=5, **_label_kw(s, contrast_text(c) if inside else txt_col))
        if horizontal:
            ax.text(v, pos, text, ha='left' if out > 0 else 'right', va='center', **kw)
        else:
            ax.text(pos, v, text, ha='center', va='bottom' if out > 0 else 'top', **kw)


def _end_label(ax, pos, v, text, s, txt_col, horizontal, pad):
    """A value label just past the end of a bar (above/below it, or right/left of it when horizontal)."""
    kw = dict(zorder=5, **_label_kw(s, txt_col))
    if horizontal:
        ax.text(v + pad if v >= 0 else v - pad, pos, text, ha='left' if v >= 0 else 'right', va='center', **kw)
    else:
        ax.text(pos, v + pad if v >= 0 else v - pad, text, ha='center', va='bottom' if v >= 0 else 'top', **kw)


# --- Basic bar / line ---

MAX_X_LABELS = 25  # More rows than this get every Nth label: readable on air and much faster to draw


def _thinned(n, keep=()):
    """Tick positions for n categories: all of them, or every Nth plus any in `keep`."""
    if n <= MAX_X_LABELS:
        return list(range(n))
    step = math.ceil(n / MAX_X_LABELS)
    return sorted(set(range(0, n, step)) | {k for k in keep if 0 <= k < n})


X_LABEL_STEPS = {"Every label": 1, "Every 2nd": 2, "Every 5th": 5, "Every 10th": 10,
                 "Years ending in 0 or 5": 5, "Years ending in 0": 10}


def _year_of(label):
    m = re.match(r"\s*(\d{4})", str(label))
    return int(m.group(1)) if m else None


def label_positions(labels, s, keep=()):
    """Which category labels to show, per the X Axis Labels setting. `keep` (e.g. a highlighted bar) always shows.

    "Years ending in 0 / 0 or 5" pick labels by their year (works for "2024-25" seasons too); if the labels
    aren't years they fall back to Auto.
    """
    n, mode = len(labels), s.get('x_label_every', "Auto")
    keep = {k for k in keep if k is not None and 0 <= k < n}
    if mode.startswith("Years"):
        years = [_year_of(l) for l in labels]
        if n and all(y is not None for y in years):
            return _make_room({i for i, y in enumerate(years) if y % X_LABEL_STEPS[mode] == 0}, keep, X_LABEL_STEPS[mode])
        mode = "Auto"
    if mode == "Auto":
        return _thinned(n, keep)
    return _make_room(set(range(0, n, X_LABEL_STEPS[mode])), keep, X_LABEL_STEPS[mode])


def _make_room(picked, keep, step):
    """Add the `keep` labels, dropping regular labels too close to them to read (e.g. 2020 next to a kept 2025)."""
    gap = math.ceil(step * 0.6)
    near = {i for i in picked for k in keep if i != k and abs(i - k) < gap}
    return sorted((picked - near) | keep)


def _precision(values):
    """Fewest decimals (up to 3) that show every value exactly, so a counting-up number ends on the real one."""
    for d in range(4):
        if all(abs(round(v, d) - v) < 1e-9 for v in values if v is not None and np.isfinite(v)):
            return d
    return 3


def _grown(values, anim, order):
    """Bar lengths part-way through the Grow reveal: bars start one after another (left to right, with `order`
    listing them in the order they land, highlighted ones last) and each eases out to its full length."""
    n, spread = len(order), 0.0 if anim['style'] == "Grow (together)" else 0.5
    rank = {i: r for r, i in enumerate(order)}
    out = []
    for i, v in enumerate(values):
        start = rank[i] * spread / (n - 1) if n > 1 else 0.0
        out.append(v * motion.ease_out(motion.local(anim['p'], start, 1 - spread)) if v is not None and np.isfinite(v) else v)
    return out


def render_basic(df, s, txt_col):
    fig, ax = _new_figure(s)
    labels = df["Label"].tolist()
    v1 = df["Value 1"].tolist()
    v2 = df["Value 2"].tolist() if s['show_v2'] else []
    x = list(range(len(labels)))
    label_kw = _label_kw(s, txt_col)

    # Highlight applies to series 1 at the chosen index
    c1 = [s['last_c1']] * len(v1)
    marked = sorted({i for i in s['highlight_idxs'] if isinstance(i, int) and 0 <= i < len(c1)})
    for i in marked:
        c1[i] = s['highlight_color']

    y_lo, y_hi = _axis_range(*y_limits(v1 + v2, _start_zero(s)), s)  # (the axis is always the full chart's)
    anim = s.get('_anim')
    full_v1, full_v2 = v1, v2
    digits = _precision(full_v1 + full_v2)
    if anim and s['chart_type'] == "Bar" and anim['style'].startswith("Grow"):
        order = [i for i in range(len(v1)) if i not in marked] + marked  # The highlighted bars land last
        v1, v2 = _grown(v1, anim, order), _grown(v2, anim, order)
    shown = lambda v: round(v, digits) if anim else v
    horizontal = s['chart_type'] == "Bar" and s['bar_orient'] == "Horizontal"
    if s['chart_type'] == "Bar":
        width_val = max(0.1, 0.8 - s['bar_gap'])  # Hard floor applied
        c2 = [s['last_c2']] * len(v2)
        if v2:
            bars = [(_bar(ax, horizontal, [i - width_val/4 for i in x], v1, c1, width_val/2), c1, full_v1),
                    (_bar(ax, horizontal, [i + width_val/4 for i in x], v2, c2, width_val/2), c2, full_v2)]
        else:
            bars = [(_bar(ax, horizontal, x, v1, c1, width_val), c1, full_v1)]
        if s['show_values']:
            for r, colors, full in bars:
                # (a bar that hasn't started growing has no label yet)
                texts = ["" if anim and v == 0 and f != 0 else format_number(shown(v), s) for v, f in zip(r.datavalues, full)]
                _bar_labels(ax, r.patches, texts, colors, s, txt_col, horizontal, y_hi - y_lo)
    else:
        m_sym = MARKERS[s['marker_symbol']]
        series = [(v1, solid(s['last_c1']), [solid(c) for c in c1])] + (
            [(v2, solid(s['last_c2']), [solid(s['last_c2'])] * len(v2))] if v2 else [])
        # Draw on: the line runs left to right, each point appearing as the line reaches it
        reach = (len(x) - 1) * motion.ease_in_out(anim['p']) if anim and anim['style'] == "Draw on" else None
        for vals, line_color, marker_colors in series:
            if reach is None:
                ax.plot(x, vals, color=line_color, linewidth=s['line_width'], zorder=2)
                ax.scatter(x, vals, color=marker_colors, s=s['marker_size']**2, marker=m_sym, zorder=3)
            else:
                done = [i for i in x if i <= reach]
                xs, ys = [x[i] for i in done], [vals[i] for i in done]
                if done and done[-1] < len(x) - 1 and np.isfinite(vals[done[-1]]) and np.isfinite(vals[done[-1] + 1]):
                    f = reach - done[-1]  # The line's tip, between two points
                    xs.append(done[-1] + f); ys.append(vals[done[-1]] + f * (vals[done[-1] + 1] - vals[done[-1]]))
                ax.plot(xs, ys, color=line_color, linewidth=s['line_width'], zorder=2)
                ax.scatter(done, ys[:len(done)], color=[marker_colors[i] for i in done], s=s['marker_size']**2,
                           marker=m_sym, zorder=3)
            if s['show_values']:
                offset = (y_hi - y_lo) * 0.03
                for i, v in enumerate(vals):
                    if reach is not None and i > reach: break
                    fade = 1.0 if reach is None else motion.clamp((reach - i) / 0.6)  # Labels fade in after the line passes
                    # Labels sit above positive points and below negative ones
                    ax.text(i, v + offset if v >= 0 else v - offset, format_number(v, s), ha='center',
                            va='bottom' if v >= 0 else 'top', zorder=5, alpha=fade, **label_kw)

    kept = sorted(set(marked) | {i for i in _chosen_strip(s) if i < len(labels)})  # These labels are always shown
    shown_labels = [_split_label(t) for t in labels] if s.get('x_label_split', "Off") != "Off" and not horizontal else labels
    _categories(ax, shown_labels, label_positions(labels, s, keep=kept), horizontal)
    y_step = _style_y(ax, s, txt_col, y_lo, y_hi, axis="x" if horizontal else "y")
    fit = dict(labels=shown_labels, keep=set(kept), thin=s['x_label_every'] == "Auto")
    return _finish(fig, ax, s, txt_col, y_lo, y_hi, horizontal=horizontal, fit_labels=fit), y_step


# --- Running total vs normal (IEM autoplot #172 style) ---

def running_series(df, s):
    """(dates, observed running total, normal running total), adding up daily amounts when the table holds those."""
    d = df.dropna(subset=["Date"]).sort_values("Date")
    obs, norm = d["Observed"].astype(float), d["Normal"].astype(float)
    if s['rt_input'] == "Daily amounts":
        last = obs.last_valid_index()
        obs = obs.fillna(0).cumsum().where(obs.index <= last) if last is not None else obs
        norm = norm.fillna(0).cumsum()
    return pd.to_datetime(d["Date"]), obs, norm


def _optional(df, col):
    """A context column as floats, or None when the table doesn't have it (e.g. pasted official data)."""
    if col not in df.columns: return None
    vals = df[col].astype(float)
    return vals if vals.notna().any() else None


def _draw_on_total(ax, dates, obs, norm, s, txt_col, reveal):
    """This year's running total drawing on, a dot riding its tip and (with `counter`) the date, running total and
    normal fixed at the top left, as in the Reel editor's data stories."""
    xs, ys = mdates.date2num(dates), obs.to_numpy()
    good = np.where(np.isfinite(ys))[0]
    if not len(good): return
    first, last = good[0], good[-1]
    u = first + (last - first) * motion.ease_in_out(reveal['p'])  # Fractional position along the days
    k = min(int(u), last)
    f = u - k
    tip_x = xs[k] + f * (xs[k + 1] - xs[k]) if k < last else xs[k]
    tip_y = ys[k] + f * (ys[k + 1] - ys[k]) if k < last else ys[k]
    ax.plot([*xs[first:k + 1], tip_x], [*ys[first:k + 1], tip_y], color=s['rt_obs_color'], linewidth=s['line_width'],
            zorder=4, solid_capstyle="round")
    ax.scatter([tip_x], [tip_y], s=(s['line_width'] * 2.6) ** 2, color=s['rt_obs_color'], edgecolors=PALETTE["WI Navy"],
               linewidths=2, zorder=5, clip_on=False)
    if not reveal.get('counter'): return
    nearest = min(int(round(u)), last)
    value = round(ys[nearest] if reveal.get('snap') else tip_y, _precision(ys[good]))  # Ends on the real number
    day = dates.iloc[nearest]
    kw = dict(xycoords="axes fraction", textcoords="offset points", ha="left", va="top", zorder=6,
              color=txt_col, fontproperties=_font("data"), alpha=reveal['counter_alpha'])
    size = s['value_sz']
    ax.annotate(f"{day:%b} {day.day}".upper(), xy=(0.012, 0.985), xytext=(0, 0), fontsize=size * 0.62, **kw)
    ax.annotate(format_number(value, s), xy=(0.012, 0.985), xytext=(0, -size * 0.95), fontsize=size * 1.7, **kw)
    if np.isfinite(norm.iloc[nearest]):
        ax.annotate(f"Average: {format_number(norm.iloc[nearest], s)}", xy=(0.012, 0.985), xytext=(0, -size * 2.95),
                    fontsize=size * 0.62, **kw)


def render_running_total(df, s, txt_col):
    fig, ax = _new_figure(s)
    dates, obs, norm = running_series(df, s)
    d = df.dropna(subset=["Date"]).sort_values("Date")
    lw = s['line_width']
    values = list(obs) + list(norm)
    rmax, rmin = _optional(d, "Range Max"), _optional(d, "Range Min")
    if s['rt_show_envelope'] and rmax is not None and rmin is not None:
        ax.fill_between(dates, rmin, rmax, color=s['rt_env_color'], alpha=s['rt_env_alpha'], linewidth=0, zorder=1.2)
        values += list(rmax) + list(rmin)
    if s['rt_show_extremes']:
        for col, color in (("Highest Year", s['rt_high_color']), ("Lowest Year", s['rt_low_color'])):
            vals = _optional(d, col)
            if vals is not None:
                ax.plot(dates, vals, color=color, linewidth=max(1, lw * 0.6), zorder=2.5)
                values += list(vals)
    ax.plot(dates, norm, color=s['rt_norm_color'], linewidth=max(1, lw * 0.6), linestyle="--", zorder=3)
    both = obs.notna() & norm.notna()
    if s['rt_show_fill'] and both.any():
        ax.fill_between(dates, obs, norm, where=both & (obs >= norm), interpolate=True, color=s['rt_surplus_color'],
                        alpha=s['rt_fill_alpha'], linewidth=0, zorder=2)
        ax.fill_between(dates, obs, norm, where=both & (obs < norm), interpolate=True, color=s['rt_deficit_color'],
                        alpha=s['rt_fill_alpha'], linewidth=0, zorder=2)
    anim = s.get('_anim')
    reveal = anim if anim and anim['style'] == "Draw on" else None
    if reveal is None:
        ax.plot(dates, obs, color=s['rt_obs_color'], linewidth=lw, zorder=4, solid_capstyle="round")
    else:
        _draw_on_total(ax, dates, obs, norm, s, txt_col, reveal)
    y_lo, y_hi = _axis_range(*y_limits(values, s['y_start_zero']), s)
    if reveal and reveal.get('counter'):  # Room for the counter at the top left: the lines there stay under 62% of the axis
        early = max((float(np.nanmax(a.to_numpy()[:max(2, int(len(a) * 0.55))])) for a in
                     [obs, norm, *[v for v in (rmax, rmin) if v is not None]] if a.notna().any()), default=y_lo)
        if early > y_lo + 0.62 * (y_hi - y_lo): y_hi = y_lo + (early - y_lo) / 0.62
    if s['rt_callout'] and obs.last_valid_index() is not None:
        i = obs.last_valid_index()
        dep = obs[i] - norm[i]
        text = f"{format_number(abs(dep), s)} {'above' if dep >= 0 else 'below'} normal"
        _callout(ax, text, (dates[i], obs[i]), s, txt_col, ha="right", offset=(-10, 20))
    _date_axis(ax, dates, s)
    y_step = _style_y(ax, s, txt_col, y_lo, y_hi)
    return _finish(fig, ax, s, txt_col, y_lo, y_hi), y_step


# --- Record & normal band (IEM autoplot #113 style) ---

def render_record_band(df, s, txt_col):
    fig, ax = _new_figure(s)
    d = df.dropna(subset=["Date"]).sort_values("Date").reset_index(drop=True)
    x = pd.to_datetime(d["Date"])
    lw = s['line_width']
    rh, rl, nh, nl = d["Record High"], d["Record Low"], d["Normal High"], d["Normal Low"]
    # Each day is a full-day-wide step, centered on its date: the cell edges are half a day either side, so the first
    # and last days are as wide as the rest (stepping "mid" between the points left them half-width)
    xe = pd.concat([x - pd.Timedelta(hours=12), x.iloc[[-1]] + pd.Timedelta(hours=12)], ignore_index=True)
    ext = lambda v: pd.concat([v, v.iloc[[-1]]], ignore_index=True)
    step = "post"
    context, actual, marks = [], [], []  # For the Build reveal: bands and record lines, then the daily temps, then the records
    band_alpha, normal_alpha = s['rb_band_alpha'], s['rb_normal_alpha']
    if s['rb_show_record_bands']:
        if s['rb_band_style'] == "Layered":
            # Record high down to normal high (warm), normal range, normal low down to record low (cool)
            warm = rh.notna() & nh.notna()
            cool = rl.notna() & nl.notna()
            if warm.any():
                context.append(ax.fill_between(xe, ext(nh), ext(rh), where=ext(warm), step=step, color=s['rb_rec_high_color'],
                                               alpha=band_alpha, linewidth=0, zorder=1.4))
            if cool.any():
                context.append(ax.fill_between(xe, ext(rl), ext(nl), where=ext(cool), step=step, color=s['rb_rec_low_color'],
                                               alpha=band_alpha, linewidth=0, zorder=1.4))
        else:
            rec = rh.notna() & rl.notna()
            if rec.any():
                context.append(ax.fill_between(xe, ext(rl), ext(rh), where=ext(rec), step=step, color=s['rb_record_color'],
                                               alpha=band_alpha, linewidth=0, zorder=1.5))
    if s['rb_record_lines']:
        context += ax.step(xe, ext(rh), where=step, color=s['rb_rec_high_line'], linewidth=s['rb_record_line_w'], zorder=1.7)
        context += ax.step(xe, ext(rl), where=step, color=s['rb_rec_low_line'], linewidth=s['rb_record_line_w'], zorder=1.7)
    nrm = nl.notna() & nh.notna()
    if nrm.any():
        context.append(ax.fill_between(xe, ext(nl), ext(nh), where=ext(nrm), step=step, color=s['rb_normal_color'],
                                       alpha=normal_alpha, linewidth=0, zorder=1.6))
    if s['rb_style'] == "Bars":
        ok = d[["Actual Low", "Actual High"]].notna().all(axis=1)
        actual += ax.bar(x[ok], (d["Actual High"] - d["Actual Low"])[ok], bottom=d["Actual Low"][ok], width=0.8,
                         color=s['rb_bar_color'], zorder=3).patches
    else:
        actual += ax.plot(x, d["Actual High"], color=s['rb_high_color'], linewidth=lw, zorder=3)
        actual += ax.plot(x, d["Actual Low"], color=s['rb_low_color'], linewidth=lw, zorder=3)
    highs, lows = record_counts(d)
    if s['rb_mark_records']:
        star = s['rb_mark_shape'] == "Star"
        size = max(40, (s['marker_size'] * (1.6 if star else 1.0)) ** 2)
        for mask, col in ((highs, "Actual High"), (lows, "Actual Low")):
            marks.append(ax.scatter(x[mask], d.loc[mask, col], marker="*" if star else "o", s=size, color=s['rb_mark_color'],
                                    edgecolors=txt_col if star else "#022E67", linewidths=1.5, zorder=5))
    anim = s.get('_anim')
    build = bool(anim and anim['style'] == "Build")
    late = motion.ease_out(motion.local(anim['p'], 0.85, 0.15)) if build else 1.0
    if s['rb_callout']:
        ax.text(0.01, 0.98, record_text(int(highs.sum()), int(lows.sum()), *tied_counts(d, highs, lows)), transform=ax.transAxes, ha="left",
                va="top", zorder=6, **(dict(alpha=late) if build else {}), **_label_kw(s, txt_col))
    if build:  # The bands and record lines wipe in first; the daily temperatures draw on after, bringing the records
        for group, frac in ((context, motion.ease_out(motion.local(anim['p'], 0.0, 0.5))),
                            (actual + marks, motion.ease_in_out(motion.local(anim['p'], 0.3, 0.55)))):
            clip = Rectangle((0, 0), frac, 1, transform=ax.transAxes)
            for art in group: art.set_clip_path(clip); art.set_clip_on(True)
    values = d[["Actual High", "Actual Low", "Normal High", "Normal Low", "Record High", "Record Low"]].stack().tolist()
    lo, hi = (min(values), max(values)) if values else (0.0, 100.0)
    pad = (hi - lo or 10) * 0.05
    y_lo, y_hi = _axis_range(lo - pad, hi + pad * (3 if s['rb_callout'] else 1), s)  # Snug, like IEM; room for the call-out
    _date_axis(ax, x, s)
    y_step = _style_y(ax, s, txt_col, y_lo, y_hi)
    return _finish(fig, ax, s, txt_col, y_lo, y_hi, zero_line=False), y_step


def record_text(n_highs, n_lows, tied_highs=0, tied_lows=0):
    """"2 record highs (1 tied) · 1 record low": new records and ties both count, and ties are called out."""
    parts = [f"{n} record {kind}{'s' if n != 1 else ''}" + (f" ({tied} tied)" if tied else "")
             for n, tied, kind in [(n_highs, tied_highs, "high"), (n_lows, tied_lows, "low")] if n]
    return " · ".join(parts) or "No records set"


def tied_counts(d, highs, lows):
    """How many of the record highs / lows only tie the old record (the same value, not a new one)."""
    return int((highs & (d["Actual High"] == d["Record High"])).sum()), int((lows & (d["Actual Low"] == d["Record Low"])).sum())


# --- Year ranking (IEM autoplot #107 / #189 style) ---

def ranking_highlight(df, s):
    """The year to highlight: the setting if present in the table, else the latest year."""
    years = df.dropna(subset=["Value"])["Year"].astype(str)
    if s['yr_highlight'] and s['yr_highlight'] in years.tolist():
        return s['yr_highlight']
    return max(years) if len(years) else None


def rank_text(df, s, year):
    r = rank_of(df, year, highest_first=s['yr_rank_dir'] == "Highest")
    if not r: return None
    rank, tied, count = r
    return f"{'T-' if tied else ''}{ordinal(rank)} {s['yr_word']} of {count} years".strip()


def _year_numbers(labels):
    """Starting year of each label ("2024-25" -> 2024), or None if any label has no year."""
    nums = labels.str.extract(r"^(\d{4})")[0]
    return None if nums.isna().any() else nums.astype(int)


def render_year_ranking(df, s, txt_col):
    fig, ax = _new_figure(s)
    full = df.dropna(subset=["Value"]).copy()
    full["Year"] = full["Year"].astype(str)
    hl = ranking_highlight(full, s)
    years = _year_numbers(full["Year"])
    horizontal = s['yr_orient'] == "Horizontal" and s['yr_style'] != "Line"
    by_year = s['yr_order'] == "By year" and years is not None
    if by_year:
        d = full.assign(_x=years).sort_values("_x").reset_index(drop=True)
    else:
        d = full.sort_values(["Value", "Year"], ascending=[s['yr_rank_dir'] == "Lowest", True]).reset_index(drop=True)
        if s['yr_top_n'] and len(d) > s['yr_top_n']:
            top = d.iloc[:s['yr_top_n']]
            d = top if hl in top["Year"].tolist() else pd.concat([top, d[d["Year"] == hl]], ignore_index=True)
    # Vertical by-year charts put the years on a numeric axis; everything else uses one slot per row
    numeric_years = by_year and not horizontal
    x = d["_x"].tolist() if numeric_years else list(range(len(d)))
    vals = full_vals = d["Value"].tolist()
    is_hl = (d["Year"] == hl).tolist()
    colors = [s['yr_hl_color'] if h else s['yr_color'] for h in is_hl]
    # Grow reveal: bars rise (and dots with them) one after another, the highlighted year last; a line draws on. The
    # average, trend and call-out come in at the end. The axis is always the finished chart's.
    anim = s.get('_anim')
    grow = bool(anim and anim['style'] == "Grow")
    late = motion.ease_out(motion.local(anim['p'], 0.7, 0.3)) if grow else 1.0
    fade = lambda a=late: dict(alpha=a) if grow else {}
    reach = (len(vals) - 1) * motion.ease_in_out(anim['p']) if grow and s['yr_style'] == "Line" else None
    digits = _precision(full_vals)
    if grow and reach is None:
        vals = _grown(vals, dict(style="Grow (staggered)", p=anim['p']),
                      [i for i, h in enumerate(is_hl) if not h] + [i for i, h in enumerate(is_hl) if h])
    started = [True] * len(vals) if not grow else (
        [i <= reach for i in range(len(vals))] if reach is not None else [v != 0 or f == 0 for v, f in zip(vals, full_vals)])
    bars = None
    if s['yr_style'] == "Dots":
        keep = [i for i in range(len(vals)) if started[i]]
        if keep:
            pts = ([vals[i] for i in keep], [x[i] for i in keep]) if horizontal else ([x[i] for i in keep], [vals[i] for i in keep])
            ax.scatter(*pts, color=[solid(colors[i]) for i in keep], s=s['marker_size'] ** 2, zorder=3)
    elif s['yr_style'] == "Line":
        if reach is None:
            ax.plot(x, vals, color=solid(s['yr_color']), linewidth=max(1, s['line_width'] * 0.5), zorder=2.5)
            ax.scatter(x, vals, color=[solid(c) for c in colors], s=s['marker_size'] ** 2, zorder=3)
        else:
            done = [i for i in range(len(vals)) if i <= reach]
            xs, ys = [x[i] for i in done], [vals[i] for i in done]
            if done and done[-1] < len(vals) - 1:
                f_ = reach - done[-1]  # The line's tip, between two years
                xs.append(x[done[-1]] + f_ * (x[done[-1] + 1] - x[done[-1]]))
                ys.append(vals[done[-1]] + f_ * (vals[done[-1] + 1] - vals[done[-1]]))
            ax.plot(xs, ys, color=solid(s['yr_color']), linewidth=max(1, s['line_width'] * 0.5), zorder=2.5)
            ax.scatter([x[i] for i in done], [vals[i] for i in done], color=[solid(colors[i]) for i in done],
                       s=s['marker_size'] ** 2, zorder=3)
    else:
        bars = _bar(ax, horizontal, x, vals, colors, 0.8 if by_year or len(d) > 40 else 0.7)
    y_lo, y_hi = _axis_range(*y_limits(full_vals, _start_zero(s)), s)
    label_kw = _label_kw(s, txt_col)
    if s['yr_avg_line'] and len(full):
        avg = full["Value"].mean()
        (ax.axvline if horizontal else ax.axhline)(avg, color=s['yr_avg_color'], linewidth=max(1, s['line_width'] * 0.4), zorder=4,
                                                   **fade())
        if s['yr_avg_label'] and late > 0:
            if horizontal:
                ax.annotate(f"Avg: {format_number(avg, s)}", xy=(avg, 0), xycoords=("data", "axes fraction"),
                            xytext=(6, 6), textcoords="offset points", ha="left", va="bottom", zorder=6, **label_kw, **fade())
            else:
                ax.annotate(f"Avg: {format_number(avg, s)}", xy=(1, avg), xycoords=("axes fraction", "data"),
                            xytext=(-6, 6), textcoords="offset points", ha="right", va="bottom", zorder=6, **label_kw, **fade())
    if s['yr_trend'] and numeric_years and len(d) > 2 and late > 0:
        slope, intercept = np.polyfit(d["_x"], d["Value"], 1)
        xs = np.array([d["_x"].min(), d["_x"].max()])
        ax.plot(xs, intercept + slope * xs, color=s['yr_trend_color'], linewidth=max(1, s['line_width'] * 0.4),
                linestyle="--", zorder=4, **fade())
        rate = (f"{slope * 10:+.1f} days".replace("-", "\u2212") if _is_dates(s)
                else format_number(slope * 10, s, signed=True))
        # Below the line, so it doesn't collide with the average label above
        ax.annotate(f"{rate} per decade", xy=(xs[-1], intercept + slope * xs[-1]),
                    xytext=(-6, -10), textcoords="offset points", ha="right", va="top", zorder=6, **label_kw, **fade())
    label_all = len(d) <= MAX_YEAR_LABELS
    if s['show_values']:
        shown = [i for i, h in enumerate(is_hl) if (label_all or h) and started[i]]  # (not yet drawn: no label yet)
        text = lambda i: format_number(round(vals[i], digits) if grow else vals[i], s)
        if bars is not None:
            _bar_labels(ax, [bars.patches[i] for i in shown], [text(i) for i in shown],
                        [colors[i] for i in shown], s, txt_col, horizontal, y_hi - y_lo)
        else:
            for i in shown:
                _end_label(ax, x[i], vals[i], text(i), s, txt_col, horizontal, (y_hi - y_lo) * 0.02)
    if s['yr_callout'] and hl in d["Year"].tolist() and late > 0:
        i = is_hl.index(True)
        text = rank_text(full, s, hl)
        if text:
            if horizontal:  # Past the end of the bar (and its value label)
                _callout(ax, text, (vals[i], x[i]), s, txt_col, ha="left", va="center",
                         offset=(12 + (s['value_sz'] * 3.5 if s['show_values'] else 0), 0), alpha=late)
            else:  # Above the bar's own value label when those are on
                _callout(ax, text, (x[i], vals[i]), s, txt_col,
                         offset=(0, 30 + (s['value_sz'] * 1.8 if s['show_values'] else 0)), alpha=late)
    mode = s.get('x_label_every', "Auto")
    fit = None
    if numeric_years:
        # Years are the axis values here, so "every 5th" and "ending in 0 or 5" are the same thing
        ax.xaxis.set_major_locator(MaxNLocator(nbins=10, integer=True) if mode == "Auto"
                                   else plt.MultipleLocator(X_LABEL_STEPS[mode]))
        if len(x): ax.set_xlim(min(x) - 1, max(x) + 1)
    else:
        keep = [is_hl.index(True)] if any(is_hl) else []
        shown = ([i for i in x if label_all or is_hl[i]] if mode == "Auto" and not by_year
                 else label_positions(d["Year"].tolist(), s, keep=keep))
        _categories(ax, d["Year"].tolist(), shown, horizontal)
        fit = dict(labels=d["Year"].tolist(), keep=set(keep), thin=mode == "Auto")
    y_step = _style_y(ax, s, txt_col, y_lo, y_hi, axis="x" if horizontal else "y")
    return _finish(fig, ax, s, txt_col, y_lo, y_hi, horizontal=horizontal, fit_labels=fit), y_step


# --- Range bars (floating bars, e.g. growing season per year; IEM autoplot #10 style) ---

def range_series(df, s):
    """Rows to draw (last N if set) with Start and End; dates whose End is before Start continue into next year."""
    d = df.dropna(subset=["Start"]).reset_index(drop=True)
    d = d.assign(Label=d["Label"].astype(str), Start=d["Start"].astype(float), End=d["End"].astype(float))
    if _is_dates(s):
        d.loc[d["End"] < d["Start"], "End"] += 365  # A Nov-Apr season ends in the following year
    if s['rg_last_n'] and len(d) > s['rg_last_n']:
        d = d.iloc[-s['rg_last_n']:].reset_index(drop=True)
    return d


def range_length_text(start, end, s):
    """Length of a range: whole days between the dates as shown, or the difference for numbers."""
    if pd.isna(start) or pd.isna(end): return ""
    return f"{round_day(end) - round_day(start)} days" if _is_dates(s) else format_number(end - start, s)


def range_highlight(d, s):
    return s['rg_highlight'] if s['rg_highlight'] in d["Label"].tolist() else None


def render_range_bars(df, s, txt_col):
    fig, ax = _new_figure(s)
    d = range_series(df, s)
    horizontal = s['rg_orient'] == "Horizontal"
    hl = range_highlight(d, s)
    pos = list(range(len(d)))
    start, end = d["Start"].tolist(), d["End"].tolist()
    colors = [s['rg_hl_color'] if l == hl else s['rg_color'] for l in d["Label"]]
    full = d["End"].notna()
    dots = [c for c in d.columns if c.startswith("Dot ") and d[c].notna().any()]
    normals = d["Normal"].tolist() if "Normal" in d and d["Normal"].notna().any() else []
    # Labels above the bar (beside it for vertical bars) need room, so those bars are slimmer. So do the normal tick's
    # label (above the bar) and the dots' year labels (below it): with full-width bars, one row's tick label runs into
    # the year labels of the row above.
    above = s['rg_label_pos'] == "Above the bar" and s['rg_labels'] != "None"
    tick_label = bool(normals) and s['rg_normal'] and s['rg_normal_label']
    dot_labels = bool(dots) and s['rg_dot_labels'] != "None"
    thick = 0.4 if (above or tick_label or dot_labels) else 0.7
    stacked = int(tick_label) + int(dot_labels)  # Labels that share the gap between two rows
    if stacked and s['rg_orient'] == "Horizontal" and len(d):
        # Big on-air label sizes don't fit between rows: shrink them to the gap, as X axis labels do
        gap_px = (s['height'] * 0.8) / (len(d) + 0.55) * (1 - thick)
        s = dict(s, value_sz=min(s['value_sz'], max(12, gap_px / (stacked * 1.3 * 100 / 72))))
    # Grow reveal: the bars run from their start to their end one row after another (the highlighted row last), then
    # the Normal ticks and year dots come in. `grown[i]` and `extras[i]` are how far row i is along each stage.
    anim = s.get('_anim')
    grow = bool(anim and anim['style'] == "Grow")
    n_rows = len(d)
    order = [i for i in range(n_rows) if d["Label"].iloc[i] != hl] + [i for i in range(n_rows) if d["Label"].iloc[i] == hl]
    rank = {row: r for r, row in enumerate(order)}
    spread = 0.5

    def stage(p, i):
        start = rank[i] * spread / (n_rows - 1) if n_rows > 1 else 0.0
        return motion.ease_out(motion.local(p, start, 1 - spread))
    grown = [stage(motion.clamp(anim['p'] / 0.7), i) if grow else 1.0 for i in range(n_rows)]
    extras = [stage(motion.clamp((anim['p'] - 0.55) / 0.45), i) if grow else 1.0 for i in range(n_rows)]
    fade = lambda a: dict(alpha=a) if grow else {}  # (a still has no alpha, so it is drawn exactly as before)
    if full.any():
        scale = pd.Series(grown, index=d.index)[full]
        _bar(ax, horizontal, d.index[full], (d.loc[full, "End"] - d.loc[full, "Start"]) * scale,
             [c for c, f in zip(colors, full) if f], thick, base=d.loc[full, "Start"])
    open_rows = ~full  # No end yet (e.g. this year's fall freeze hasn't happened): mark the start only
    if open_rows.any() and not (grow and not any(grown[i] > 0 for i in np.where(open_rows)[0])):
        pts = (d.loc[open_rows, "Start"], d.index[open_rows])
        ax.scatter(*(pts if horizontal else pts[::-1]), marker="|" if horizontal else "_", s=(s['marker_size'] * 2) ** 2,
                   linewidths=4, color=[solid(c) for c, o in zip(colors, open_rows) if o], zorder=3,
                   **fade(float(np.mean([grown[i] for i in np.where(open_rows)[0]]))))
    values = start + [e for e in end if pd.notna(e)] + [n for n in normals if pd.notna(n)]
    lo, hi = (min(values), max(values)) if values else (0.0, 10.0)
    span = (hi - lo) or 10.0
    # Snug like IEM's plots, with room past the ends for labels / call-out when they're on
    room = 0.18 if (s['rg_labels'] != "None" or s['rg_callout']) else 0.04
    y_lo = lo - span * (room if s['rg_labels'] == "Ends" and not above else 0.04)
    y_hi = hi + span * room
    if _start_zero(s):  # Rain and snow can't go below 0: the axis starts there, not in the room left for labels
        y_lo = 0.0 if lo >= 0 else min(y_lo, 0.0)
    if s['rg_track'] and _is_dates(s):  # The track is the whole year
        y_lo, y_hi = min(y_lo, 1.0), max(y_hi, 365.0)
    y_lo, y_hi = _axis_range(y_lo, y_hi, s)
    if s['rg_track'] and len(d):  # The whole scale behind each row, under the bars
        track = _bar(ax, horizontal, d.index, [y_hi - y_lo] * len(d), [s['rg_track_color']] * len(d), thick, base=y_lo,
                     zorder=1.5)
        for p in track.patches: p.set_alpha(s['rg_track_alpha'])
    pad = (y_hi - y_lo) * 0.01
    if s['rg_avg_lines'] and len(d):
        for avg in (np.nanmean(start), np.nanmean([e for e in end if pd.notna(e)] or [np.nan])):
            if pd.notna(avg):
                (ax.axvline if horizontal else ax.axhline)(avg, color=s['rg_avg_color'], linestyle="--",
                                                           linewidth=max(1, s['line_width'] * 0.3), zorder=4)
    kw = dict(zorder=5, **_label_kw(s, txt_col))
    # A year dot can sit right at a bar's end (the record year), so labels past the ends clear the dot's radius
    clear = s['marker_size'] * 0.9 + 2 if dots else 0
    for i in pos:
        lk = dict(kw, **fade(motion.clamp((grown[i] - 0.6) / 0.4)))  # Labels appear as the bar lands
        if grow and lk['alpha'] <= 0: continue
        if s['rg_labels'] == "Ends":
            texts = [(start[i], format_number(start[i], s), -1)] + ([(end[i], format_number(end[i], s), 1)] if pd.notna(end[i]) else [])
        elif s['rg_labels'] == "Length" and pd.notna(end[i]):
            texts = [(end[i], range_length_text(start[i], end[i], s), 1)]
        else:
            texts = []
        for v, text, side in texts:
            if side < 0 and not above and not _is_dates(s) and v <= y_lo + (y_hi - y_lo) * 1e-6:
                # The least is the axis floor (e.g. 0" of snow): no room left of the bar, so the label goes above its
                # left end, with a little buffer from the axis line
                gap = s['value_sz'] * 0.45 + 2
                if horizontal:
                    ax.annotate(text, (v, i - thick / 2 - 0.04), xytext=(gap, 0), textcoords="offset points",
                                ha='left', va='bottom', **lk)
                else:
                    ax.annotate(text, (i - thick / 2 - 0.04, v), xytext=(0, gap), textcoords="offset points",
                                ha='right', va='bottom', **lk)
                continue
            if above and horizontal:  # Above the bar, centered on the end (or the middle of the bar for the length)
                mid = (start[i] + end[i]) / 2 if s['rg_labels'] == "Length" else v
                ax.text(mid, i - thick / 2 - 0.04, text, ha='center', va='bottom', **lk)
            elif above:  # Vertical bars: beside the bar, level with the end
                ax.text(i + thick / 2 + 0.04, v, text, ha='left', va='center', **lk)
            elif horizontal:
                ax.annotate(text, (v + side * pad, i), xytext=(side * clear, 0), textcoords="offset points",
                            ha='left' if side > 0 else 'right', va='center', **lk)
            else:
                ax.annotate(text, (i, v + side * pad), xytext=(0, side * clear), textcoords="offset points",
                            ha='center', va='bottom' if side > 0 else 'top', **lk)
    xy = (lambda p, v: (v, p)) if horizontal else (lambda p, v: (p, v))  # (row position, value) -> point
    if normals and s['rg_normal']:
        half = thick * 0.75  # The tick reaches a little past the bar
        for i, n in enumerate(normals):
            if pd.isna(n) or (grow and extras[i] <= 0): continue
            lk = dict(kw, **fade(extras[i]))
            (x0, y0), (x1, y1) = xy(i - half, n), xy(i + half, n)
            ax.plot([x0, x1], [y0, y1], color=s['rg_normal_color'], linewidth=max(2, s['line_width'] * 0.6),
                    solid_capstyle="butt", zorder=4, **fade(extras[i]))
            if s['rg_normal_label']:
                text = f"Normal {format_number(n, s)}"
                if horizontal:
                    # Centered on the tick, unless that runs into the label above the bar's left end (a least at the
                    # axis floor): then it starts at the tick instead
                    px = (s['width'] * 0.8) / ((y_hi - y_lo) or 1)  # Rough pixels per unit
                    char = s['value_sz'] * 0.62 * 100 / 72
                    floor_label = (pd.notna(start[i]) and start[i] <= y_lo + (y_hi - y_lo) * 1e-6 and not above
                                   and s['rg_labels'] == "Ends")
                    floor_right = (s['value_sz'] * 0.45 + 2) * 100 / 72 + len(format_number(start[i], s)) * char if floor_label else 0
                    left_edge = (n - y_lo) * px - len(text) * char / 2
                    if floor_label and left_edge < floor_right + 8:
                        ax.text(n, i - half - 0.03, text, ha='left', va='bottom', **lk)
                    else:
                        ax.text(n, i - half - 0.03, text, ha='center', va='bottom', **lk)
                else:
                    ax.text(i + half + 0.03, n, text, ha='left', va='center', **lk)
    if dots:
        years = [y.strip() for y in str(s['rg_dot_years']).split(",")]
        for k, col in enumerate(dots):
            color = s[f"rg_dot_c{col.split()[1]}"] if s['rg_dot_mode'] == "Each year" else s['rg_dot_color']
            vals = d[col]
            ok = vals.notna()
            if not ok.any(): continue
            if grow:  # Each dot pops in (grows and fades up) with its row
                for i, v in zip(d.index[ok], vals[ok]):
                    if extras[i] <= 0: continue
                    ax.scatter(*xy(i, v), s=(s['marker_size'] * 1.8 * (0.3 + 0.7 * extras[i])) ** 2, color=solid(color),
                               edgecolors=PALETTE["WI Navy"], linewidths=2, zorder=5, clip_on=False, alpha=extras[i])
            else:
                x, y = zip(*[xy(i, v) for i, v in zip(d.index[ok], vals[ok])])
                ax.scatter(x, y, s=(s['marker_size'] * 1.8) ** 2, color=solid(color), edgecolors=PALETTE["WI Navy"],
                           linewidths=2, zorder=5, clip_on=False)  # A dot at the axis floor isn't cut in half
            idx = int(col.split()[1]) - 1
            label = years[idx] if idx < len(years) and years[idx] else col
            if s['rg_dot_labels'] == "All" or (s['rg_dot_labels'] == "Latest" and k == len(dots) - 1):
                for i, v in zip(d.index[ok], vals[ok]):
                    if grow and extras[i] <= 0: continue
                    lk = dict(kw, **fade(extras[i]))
                    if horizontal:
                        ax.text(v, i + thick / 2 + 0.05, label, ha='center', va='top', **lk)
                    else:
                        ax.text(i - thick / 2 - 0.05, v, label, ha='right', va='center', **lk)  # Left of the bar; the Normal label is on the right
    if s['rg_callout'] and hl is not None:
        i = d["Label"].tolist().index(hl)
        if pd.notna(end[i]):
            text = range_length_text(start[i], end[i], s)
            extra = s['value_sz'] * 3.5 if s['rg_labels'] != "None" else 0
            seen = motion.ease_out(motion.local(anim['p'], 0.85, 0.15)) if grow else 1.0  # The call-out comes in last
            if seen <= 0:
                pass
            elif horizontal:
                _callout(ax, text, (end[i], i), s, txt_col, ha="left", va="center", offset=(12 + extra, 0), alpha=seen)
            else:
                _callout(ax, text, (i, end[i]), s, txt_col, offset=(0, 20 + (s['value_sz'] * 1.6 if extra else 0)), alpha=seen)
    names = d["Label"].tolist()
    keep = [names.index(hl)] if hl else []
    _categories(ax, names, label_positions(names, s, keep=keep), horizontal)
    y_step = _style_y(ax, s, txt_col, y_lo, y_hi, axis="x" if horizontal else "y")
    fit = dict(labels=names, keep=set(keep), thin=s['x_label_every'] == "Auto")
    return _finish(fig, ax, s, txt_col, y_lo, y_hi, horizontal=horizontal, zero_line=not _is_dates(s), fit_labels=fit), y_step


RENDERERS = {"Bar": render_basic, "Line": render_basic, "Running Total vs Normal": render_running_total,
             "Record & Normal Band": render_record_band, "Year Ranking": render_year_ranking,
             "Range Bars": render_range_bars}


def render(df, s, txt_col):
    """Draw the chart for `s['chart_type']`. Returns (png bytes, Y interval actually used)."""
    if txt_col not in TEXT_COLORS.values():  # Graphs sit on white: text drawn on the transparent canvas is never White
        txt_col = PALETTE["WI Navy"]
    return RENDERERS[s['chart_type']](df, s, txt_col)


def summary(df, s):
    """One-line numbers for the preset charts (to type into Max), or None for basic charts."""
    ct = s['chart_type']
    if ct == "Running Total vs Normal":
        dates, obs, norm = running_series(df, s)
        i = obs.last_valid_index()
        if i is None or pd.isna(norm[i]): return None
        dep = obs[i] - norm[i]
        pct = f" ({obs[i] / norm[i] * 100:.0f}% of normal)" if norm[i] > 0 else ""
        return (f"Through {dates[i]:%b} {dates[i].day}: observed {format_number(obs[i], s)} · normal "
                f"{format_number(norm[i], s)} · {format_number(dep, s, signed=True)}{pct}")
    if ct == "Record & Normal Band":
        d = df.dropna(subset=["Date"])
        highs, lows = record_counts(d)
        avg, norm = (d["Actual High"] + d["Actual Low"]) / 2, (d["Normal High"] + d["Normal Low"]) / 2
        known = avg.notna() & norm.notna()
        above = int((avg[known] > norm[known]).sum())
        return f"{record_text(int(highs.sum()), int(lows.sum()), *tied_counts(d, highs, lows))} · {above} of {int(known.sum())} days above normal"
    if ct == "Year Ranking":
        d = df.dropna(subset=["Value"])
        hl = ranking_highlight(d, s)
        text = rank_text(d, s, hl) if hl else None
        if not text: return None
        value = d.loc[d["Year"].astype(str) == hl, "Value"].iloc[0]
        return f"{hl}: {text} ({format_number(value, s)}) · average {format_number(d['Value'].mean(), s)}"
    if ct == "Range Bars":
        d = range_series(df, s)
        if d.empty: return None
        both = d.dropna(subset=["End"])
        a_start, a_end = both["Start"].mean(), both["End"].mean()
        avg = (f"average {format_number(a_start, s)} – {format_number(a_end, s)} "
               f"({range_length_text(a_start, a_end, s)})") if len(both) else ""
        hl = range_highlight(d, s)
        if hl is None: return avg[:1].upper() + avg[1:] or None
        row = d[d["Label"] == hl].iloc[0]
        span = (f"{format_number(row['Start'], s)} – {format_number(row['End'], s)} "
                f"({range_length_text(row['Start'], row['End'], s)})" if pd.notna(row["End"])
                else f"{format_number(row['Start'], s)} – (no end yet)")
        return f"{hl}: {span}" + (f" · {avg}" if avg else "")
    return None


# --- Legend (a separate PNG, for charts that need a key) ---

LEGEND_IDS = ["rg_range", "rg_normal", "rg_dots", *[f"rg_dot{n}" for n in range(1, 6)],
              "rb_rec_high_band", "rb_rec_low_band", "rb_record_band", "rb_normal_band", "rb_rec_high_line",
              "rb_rec_low_line", "rb_high", "rb_low", "rb_bars", "rb_mark",
              "rt_obs", "rt_norm", "rt_env", "rt_high", "rt_low", "rt_surplus", "rt_deficit",
              "ser1", "ser2", "yr_bars", "yr_hl", "yr_avg", "yr_trend"]  # Each can have its own wording (setting leg_<id>)


def legend_items(df, s):
    """What the legend shows for this chart: dicts of id, kind (bar, band, line, dash, dot, star, tick), color,
    alpha, default wording and the wording used (the leg_<id> setting, if typed). Empty when there is nothing to
    tell apart: a key for a single thing isn't worth a graphic."""
    ct, items = s['chart_type'], []

    def add(id_, kind, color, label, alpha=1.0):
        typed = str(s.get(f"leg_{id_}") or "").strip()
        items.append(dict(id=id_, kind=kind, color=color, alpha=alpha, default=label, label=typed or label))

    if ct == "Range Bars":
        add("rg_range", "bar", s['rg_color'], "Range (least to most)")
        if "Normal" in df and df["Normal"].notna().any() and s['rg_normal']:
            add("rg_normal", "tick", s['rg_normal_color'], "Normal")
        dots = [n for n in range(1, 6) if f"Dot {n}" in df and df[f"Dot {n}"].notna().any()]
        years = [y.strip() for y in str(s['rg_dot_years']).split(",")]
        names = [years[n - 1] if n - 1 < len(years) and years[n - 1] else f"Dot {n}" for n in dots]
        if dots and s['rg_dot_mode'] == "Each year":
            for n, name in zip(dots, names):
                add(f"rg_dot{n}", "dot", s[f"rg_dot_c{n}"], name)
        elif dots:
            add("rg_dots", "dot", s['rg_dot_color'], "Recent years: " + ", ".join(names))
    elif ct == "Record & Normal Band":
        d = df.dropna(subset=["Date"])
        has = lambda *cols: all(c in d and d[c].notna().any() for c in cols)
        if s['rb_show_record_bands']:
            if s['rb_band_style'] == "Layered":
                if has("Record High", "Normal High"):
                    add("rb_rec_high_band", "band", s['rb_rec_high_color'], "Record high range", s['rb_band_alpha'])
                if has("Record Low", "Normal Low"):
                    add("rb_rec_low_band", "band", s['rb_rec_low_color'], "Record low range", s['rb_band_alpha'])
            elif has("Record High", "Record Low"):
                add("rb_record_band", "band", s['rb_record_color'], "Record range", s['rb_band_alpha'])
        if has("Normal High", "Normal Low"):
            add("rb_normal_band", "band", s['rb_normal_color'], "Normal range", s['rb_normal_alpha'])
        if s['rb_record_lines']:
            add("rb_rec_high_line", "line", s['rb_rec_high_line'], "Record high")
            add("rb_rec_low_line", "line", s['rb_rec_low_line'], "Record low")
        if s['rb_style'] == "Bars":
            add("rb_bars", "bar", s['rb_bar_color'], "Daily low to high")
        else:
            add("rb_high", "line", s['rb_high_color'], "High")
            add("rb_low", "line", s['rb_low_color'], "Low")
        if s['rb_mark_records'] and has("Actual High", "Actual Low"):
            highs, lows = record_counts(d.sort_values("Date").reset_index(drop=True))
            if highs.any() or lows.any():
                add("rb_mark", "star" if s['rb_mark_shape'] == "Star" else "dot", s['rb_mark_color'], "New record")
    elif ct == "Running Total vs Normal":
        d = df.dropna(subset=["Date"])
        add("rt_obs", "line", s['rt_obs_color'], "This year")
        add("rt_norm", "dash", s['rt_norm_color'], "Normal")
        if s['rt_show_envelope'] and "Range Max" in d and "Range Min" in d and d["Range Max"].notna().any():
            add("rt_env", "band", s['rt_env_color'], "Range of all years", s['rt_env_alpha'])
        if s['rt_show_extremes']:
            if "Highest Year" in d and d["Highest Year"].notna().any():
                add("rt_high", "line", s['rt_high_color'], "Highest year")
            if "Lowest Year" in d and d["Lowest Year"].notna().any():
                add("rt_low", "line", s['rt_low_color'], "Lowest year")
        if s['rt_show_fill']:
            add("rt_surplus", "band", s['rt_surplus_color'], "Above normal", s['rt_fill_alpha'])
            add("rt_deficit", "band", s['rt_deficit_color'], "Below normal", s['rt_fill_alpha'])
    elif ct in ("Bar", "Line") and s['show_v2']:
        kind = "bar" if ct == "Bar" else "line"
        add("ser1", kind, s['last_c1'], "Series 1")
        add("ser2", kind, s['last_c2'], "Series 2")
    elif ct == "Year Ranking":
        add("yr_bars", {"Bars": "bar", "Dots": "dot", "Line": "line"}[s['yr_style']], s['yr_color'], "Other years")
        add("yr_hl", {"Bars": "bar", "Dots": "dot", "Line": "line"}[s['yr_style']], s['yr_hl_color'], "Highlighted year")
        if s['yr_avg_line']: add("yr_avg", "line", s['yr_avg_color'], "Average")
        if s['yr_trend']: add("yr_trend", "line", s['yr_trend_color'], "Trend")
    return items if len(items) >= 2 else []


def render_legend(df, s, txt_col):
    """The legend as a transparent PNG sized to its content (None when there's nothing to show). Entries run left
    to right and wrap onto more rows when they would be wider than the canvas."""
    items = legend_items(df, s)
    if not items:
        return None
    if txt_col not in TEXT_COLORS.values():
        txt_col = PALETTE["WI Navy"]
    size = s.get('legend_sz', 23)
    fp = _font('label').copy()
    fp.set_size(size)
    dpi = 100
    px = size * dpi / 72  # One "em" in pixels
    # Proportions measured from the legend bar on the Max graphics (22 px capitals, 44 px swatches, 55 px rows)
    sw_w, sw_h, text_gap, entry_gap, row_h, pad = px * 1.4, px * 1.1, px * 0.62, px * 1.9, px * 1.7, 4
    thick = px * 0.22  # Line swatches
    pts = lambda v: v * 72 / dpi
    fig = plt.figure(figsize=(1, 1), dpi=dpi)
    renderer = FigureCanvasAgg(fig).get_renderer()
    if s.get('legend_caps', True):
        for it in items: it['label'] = it['label'].upper()
    widths = [sw_w + text_gap + renderer.get_text_width_height_descent(it['label'], fp, False)[0] for it in items]
    limit = max(s['width'], max(widths) + 2 * pad)
    rows, x = [[]], pad
    for it, w in zip(items, widths):
        if rows[-1] and x + w > limit - pad:
            rows.append([]); x = pad
        rows[-1].append((it, x, w)); x += w + entry_gap
    total_w = max(r[-1][1] + r[-1][2] for r in rows) + pad
    total_h = row_h * len(rows)
    fig.set_size_inches(total_w / dpi, total_h / dpi)
    fig.patch.set_alpha(0)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, total_w); ax.set_ylim(total_h, 0); ax.axis("off")
    for r, row in enumerate(rows):
        cy = row_h * (r + 0.5)
        for it, x0, _ in row:
            color, kind = it['color'], it['kind']
            x1 = x0 + sw_w
            if kind in ("bar", "band"):
                stops = gradient_stops(color)
                if stops:  # Gradient bars: the end color to the base color across the swatch
                    cmap = LinearSegmentedColormap.from_list("g", list(stops))
                    ax.imshow([[0, 1]], cmap=cmap, extent=(x0, x1, cy + sw_h / 2, cy - sw_h / 2), aspect="auto",
                              zorder=2)
                else:
                    ax.add_patch(Rectangle((x0, cy - sw_h / 2), sw_w, sw_h, color=color, alpha=it['alpha'], linewidth=0))
            elif kind in ("line", "dash"):
                ax.plot([x0, x1], [cy, cy], color=solid(color), linewidth=pts(thick), solid_capstyle="butt",
                        linestyle=(0, (2.2, 1.2)) if kind == "dash" else "-")
            elif kind == "tick":
                ax.add_patch(Rectangle((x0 + sw_w / 2 - thick / 2, cy - sw_h / 2), thick, sw_h, color=solid(color), linewidth=0))
            else:  # A dot or star, as drawn on the chart: outlined in WI Navy
                ax.plot([x0 + sw_w / 2], [cy], marker="*" if kind == "star" else "o", markersize=pts(px * (1.0 if kind == "star" else 0.8)),
                        markerfacecolor=solid(color), markeredgecolor=PALETTE["WI Navy"], markeredgewidth=2, linestyle="none")
            t = ax.text(x1 + text_gap, cy, it['label'], color=txt_col, fontproperties=fp, va="center_baseline", ha="left")
            t.set_path_effects([pe.withStroke(linewidth=AXIS_BOLD * size, foreground=txt_col)])
    buf = io.BytesIO()
    fig.savefig(buf, format="png", transparent=True, dpi=dpi)
    plt.close(fig)
    return buf.getvalue()
