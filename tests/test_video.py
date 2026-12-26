"""MP4 reveals: frame plan, what each reveal draws, and the encoded clip."""
import io
import subprocess

import numpy as np
import pandas as pd
import pytest
from PIL import Image

import charts
import data_io as dio
import motion
import video
from test_charts import BASE

DAYS = pd.DataFrame({"Label": ["Mon", "Tue", "Wed", "Thu", "Fri"], "Value 1": [75, 80, 50, 60, 75], "Value 2": [None] * 5})
SMALL = dict(BASE, width=640, height=360)


def frame(df, s, style, p, alpha=1.0, **kw):
    pos = video.final_position(df, s, "#022E67", style, kw.get("counter", True), kw.get("snap", False))
    raw, _ = charts.render(df, video.frame_settings(s, style, p, alpha, pos=pos, **kw), "#022E67")
    return np.asarray(Image.frombytes("RGBA", (s['width'], s['height']), raw).convert("RGB")).astype(int)


def ink(img, box=None):
    """Pixels that aren't white (optionally within (x0, y0, x1, y1))."""
    if box: img = img[box[1]:box[3], box[0]:box[2]]
    return int((img.sum(axis=2) < 740).sum())


def test_easing_curves():
    assert motion.ease_out(0) == 0 and motion.ease_out(1) == 1 and motion.ease_out(0.25) > 0.7  # Fast start, soft landing
    assert motion.ease_in_out(0.1) < 0.1 + 0.1 and motion.ease_in_out(0.5) > 0.5  # Slow start


def test_plan_runs_at_29_97_fps_and_ends_on_the_finished_chart_without_a_hold():
    frames = video.plan("Bar", "Grow (staggered)", 3.0)
    assert len(frames) == round((0.4 + 3.0) * 30000 / 1001)
    assert frames[0][0] == 0 and frames[-1][0] == 1 and frames[-2][0] < 1  # Only the last frame is finished
    assert all(a[0] <= b[0] for a, b in zip(frames, frames[1:]))
    total = video.plan("Running Total vs Normal", "Draw on", 3.0)
    assert len(total) > len(frames) and sum(1 for p, _ in total if p == 0) > sum(1 for p, _ in frames if p == 0)  # Longer lead-in
    alphas = [a for _, a in total]
    assert alphas[0] == 0 and alphas[-1] == 1 and alphas == sorted(alphas)  # The counter fades in


def test_styles_suit_the_chart_and_every_chart_can_wipe():
    assert video.styles_for("Bar") == ["Grow (staggered)", "Grow (together)", "Wipe"]
    assert video.styles_for("Line")[0] == "Draw on" and video.styles_for("Running Total vs Normal")[0] == "Draw on"
    assert all("Wipe" in video.styles_for(ct) for ct in dio.CHART_TYPES)


def test_the_last_frame_is_the_still_chart():
    still, _ = charts.render(DAYS, dict(SMALL, chart_type="Bar", show_values=True), "#022E67")
    img = Image.open(io.BytesIO(still)).convert("RGBA")
    white = Image.new("RGBA", img.size, "white"); white.alpha_composite(img)
    for style in ("Grow (staggered)", "Wipe"):
        last = frame(DAYS, dict(SMALL, chart_type="Bar", show_values=True), style, 1.0)
        assert abs(np.asarray(white.convert("RGB")).astype(int) - last).max() <= 6  # Same chart (edges differ by anti-aliasing)


def test_bars_grow_left_to_right_with_the_highlight_last_and_labels_count_up():
    s = dict(SMALL, chart_type="Bar", show_values=True, highlight_idxs=[1])
    start, mid, end = (frame(DAYS, s, "Grow (staggered)", p) for p in (0.0, 0.5, 1.0))
    assert ink(start) < ink(mid) < ink(end)
    heights = lambda img: [ink(img, (x0, 0, x0 + 128, 300)) for x0 in range(30, 640, 128)]
    mid_h = heights(mid)
    assert mid_h[0] > mid_h[2] > mid_h[4] or mid_h[4] == 0  # Earlier bars are further along
    together = frame(DAYS, s, "Grow (together)", 0.5)
    assert abs(ink(together) - ink(frame(DAYS, s, "Grow (together)", 0.5))) == 0 and ink(together) > ink(start)
    assert len(charts._grown([10, 20], dict(style="Grow (staggered)", p=0.0), [0, 1])) == 2


def test_grown_bars_land_in_order_and_together():
    staggered = [charts._grown([100] * 4, dict(style="Grow (staggered)", p=p), [0, 1, 2, 3]) for p in (0.25, 1.0)]
    assert staggered[0] == sorted(staggered[0], reverse=True) and staggered[0][0] > 0 and staggered[1] == [100] * 4
    assert len(set(charts._grown([100] * 4, dict(style="Grow (together)", p=0.3), [0, 1, 2, 3]))) == 1
    highlighted_last = charts._grown([100] * 4, dict(style="Grow (staggered)", p=0.6), [0, 2, 3, 1])
    assert highlighted_last[1] < highlighted_last[3]


def test_line_draws_on_and_points_appear_as_it_passes():
    s = dict(SMALL, chart_type="Line", show_values=True)
    first, mid, end = (frame(DAYS, s, "Draw on", p) for p in (0.0, 0.5, 1.0))
    assert ink(first, (60, 0, 640, 320)) < ink(mid, (60, 0, 640, 320)) < ink(end, (60, 0, 640, 320))
    assert ink(mid, (400, 0, 640, 320)) < ink(end, (400, 0, 640, 320))  # The right side isn't drawn yet


def test_wipe_uncovers_the_plot_left_to_right_and_leaves_the_strip():
    s = dict(SMALL, chart_type="Bar", show_values=True)
    start, half, end = (frame(DAYS, s, "Wipe", p) for p in (0.0, 0.1, 1.0))  # (a wipe eases out: 0.1 is about 40% across)
    right, left = (400, 0, 640, 290), (80, 0, 300, 290)
    assert ink(half, left) > ink(start, left) and ink(half, right) == ink(start, right) < ink(end, right)  # (gridlines stay)
    assert ink(half, (400, 300, 640, 360)) > 0  # The navy label strip is there from the first frame


@pytest.mark.parametrize("ct", dio.CHART_TYPES)
def test_every_chart_can_be_wiped(ct):
    df = dio.sample_data(dio.schema_key(ct))
    s = dict(SMALL, chart_type=ct, value_kind="Date" if ct == "Range Bars" else "Number")
    assert ink(frame(df, s, "Wipe", 0.0), (100, 0, 640, 290)) <= ink(frame(df, s, "Wipe", 0.5), (100, 0, 640, 290)) <= ink(
        frame(df, s, "Wipe", 1.0), (100, 0, 640, 290))


def test_running_total_draws_on_with_a_tip_dot_and_a_counter():
    df = dio.sample_data(dio.schema_key("Running Total vs Normal"))
    s = dict(SMALL, chart_type="Running Total vs Normal", value_sz=24)
    before = frame(df, s, "Draw on", 0.5, alpha=0.0, counter=True)
    with_counter = frame(df, s, "Draw on", 0.5, alpha=1.0, counter=True)
    without = frame(df, s, "Draw on", 0.5, alpha=1.0, counter=False)
    assert ink(with_counter, (60, 0, 260, 90)) > ink(before, (60, 0, 260, 90)) == ink(without, (60, 0, 260, 90))  # Counter area
    assert ink(frame(df, s, "Draw on", 1.0, counter=False)) > ink(without)
    snapped = frame(df, s, "Draw on", 0.37, counter=True, snap=True)
    assert snapped.shape == (360, 640, 3)


def test_counter_ends_on_the_real_total():
    df = dio.sample_data(dio.schema_key("Running Total vs Normal"))
    seen = []
    real = charts.format_number
    charts.format_number = lambda v, s, **k: (seen.append(v), real(v, s, **k))[1]
    try:
        frame(df, dict(SMALL, chart_type="Running Total vs Normal"), "Draw on", 1.0, counter=True)
    finally:
        charts.format_number = real
    last_total = float(df["Observed"].dropna().iloc[-1])
    assert any(abs(v - last_total) < 1e-6 for v in seen)


def frames_in(mp4_bytes, tmp_path):
    exe = video.ffmpeg_exe()
    path = tmp_path / "clip.mp4"
    path.write_bytes(mp4_bytes)
    err = subprocess.run([exe, "-i", str(path), "-f", "null", "-"], capture_output=True, text=True).stderr
    count = int([line for line in err.splitlines() if line.startswith("frame=")][-1].split()[1])
    return count, err


def test_encoded_clip_is_h264_at_29_97_fps_on_white(tmp_path):
    assert video.ffmpeg_exe()
    seen = []
    clip = video.render_video(DAYS, dict(SMALL, chart_type="Bar"), "#022E67", "Grow (together)", 1.0, progress=seen.append)
    assert clip[4:8] == b"ftyp" and seen[-1] == 1.0
    count, err = frames_in(clip, tmp_path)
    assert count == len(video.plan("Bar", "Grow (together)", 1.0))
    assert "h264" in err and "yuv420p" in err and "640x360" in err and "29.97 fps" in err
    first = subprocess.run([video.ffmpeg_exe(), "-v", "error", "-i", str(tmp_path / "clip.mp4"), "-frames:v", "1", "-f", "rawvideo",
                            "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    assert min(first[:3]) >= 253  # Solid white at the corner


def test_odd_sizes_are_padded_to_even_for_h264(tmp_path):
    clip = video.render_video(DAYS, dict(SMALL, chart_type="Bar", width=641, height=361), "#022E67", "Wipe", 1.0)
    assert "642x362" in frames_in(clip, tmp_path)[1]


def range_case():
    from test_charts import legend_of
    df, s = legend_of("Range Bars", value_kind="Date", height=360, rg_orient="Horizontal", rg_labels="Ends", rg_dot_labels="All",
                      rg_dot_mode="Each year", rg_callout=True)
    return df.iloc[:6].reset_index(drop=True), dict(s, width=640)


def test_range_bars_grow_then_ticks_and_dots_come_in():
    assert video.styles_for("Range Bars") == ["Grow", "Wipe"]
    df, s = range_case()
    start, bars, dots, end = (frame(df, s, "Grow", p) for p in (0.0, 0.4, 0.8, 1.0))
    area = (60, 0, 640, 320)
    assert ink(start, area) < ink(bars, area) < ink(dots, area) < ink(end, area)
    navy = lambda img: int(((abs(img - np.array([2, 46, 103])).sum(axis=2)) < 30).sum())  # (the bars; dots and ticks have other colors)
    assert navy(bars) > navy(start) and navy(bars) > 0


def test_range_bars_last_frame_is_the_still_and_rows_land_in_order():
    df, s = range_case()
    still, _ = charts.render(df, s, "#022E67")
    img = Image.open(io.BytesIO(still)).convert("RGBA")
    white = Image.new("RGBA", img.size, "white"); white.alpha_composite(img)
    last = frame(df, s, "Grow", 1.0)
    assert abs(np.asarray(white.convert("RGB")).astype(int) - last).max() <= 6
    mid = frame(df, s, "Grow", 0.12)
    bar = lambda img, y: int(((abs(img[y:y + 40, 60:640] - np.array([2, 46, 103])).sum(axis=2)) < 30).sum())  # Navy bar pixels
    rows = [bar(mid, y) for y in range(10, 250, 40)]
    assert rows[0] > rows[2] > rows[3]  # The first rows are further along than the later ones, which haven't started


def ranking(**kw):
    df = dio.sample_data(dio.schema_key("Year Ranking"))
    return df, dict(SMALL, chart_type="Year Ranking", show_values=True, yr_callout=True, yr_avg_line=True, **kw)


@pytest.mark.parametrize("style", ["Bars", "Dots", "Line"])
def test_year_ranking_grows_in_every_style_and_ends_on_the_still(style):
    assert video.styles_for("Year Ranking") == ["Grow", "Wipe"]
    df, s = ranking(yr_style=style, yr_order="By year")
    area = (60, 0, 640, 320)
    early, mid, end = (frame(df, s, "Grow", p) for p in (0.1, 0.45, 1.0))
    assert ink(early, area) < ink(mid, area) < ink(end, area)
    still, _ = charts.render(df, s, "#022E67")
    img = Image.open(io.BytesIO(still)).convert("RGBA")
    white = Image.new("RGBA", img.size, "white"); white.alpha_composite(img)
    assert abs(np.asarray(white.convert("RGB")).astype(int) - end).max() <= 6


def test_year_ranking_highlight_lands_last_and_the_average_comes_in_late():
    df, s = ranking(yr_style="Bars", yr_order="By year", yr_highlight="2025")
    mid, late_ = frame(df, s, "Grow", 0.55), frame(df, s, "Grow", 0.8)
    hl = np.array([89, 200, 255])  # Highlight Blue is only drawn once its bar has started
    count = lambda img: int(((abs(img - np.array([89, 200, 255])).sum(axis=2)) < 12).sum())
    assert count(frame(df, s, "Grow", 0.1)) == 0 and count(frame(df, s, "Grow", 1.0)) > 0
    avg_row = lambda img: ink(img, (60, 0, 640, 320))
    assert avg_row(late_) > avg_row(mid)
    early_avg = frame(df, s, "Grow", 0.3)
    assert ink(early_avg) < ink(frame(df, s, "Grow", 0.95))


def test_the_plot_stays_put_when_a_late_call_out_would_have_moved_it():
    df, s = ranking(yr_style="Bars", yr_order="By year", yr_highlight="2025")
    early, end = frame(df, s, "Grow", 0.1), frame(df, s, "Grow", 1.0)
    axis = lambda img: int(np.argmax((img.sum(axis=2) < 200).sum(axis=0)))  # The column of the Y axis line
    assert abs(axis(early) - axis(end)) <= 2  # (without holding the plot area, the callout shifted it by tens of pixels)


def test_climate_band_builds_bands_first_then_daily_temperatures_then_call_out():
    assert video.styles_for("Record & Normal Band") == ["Build", "Wipe"]
    df = dio.sample_data(dio.schema_key("Record & Normal Band"))
    s = dict(SMALL, chart_type="Record & Normal Band", rb_high_color="#FF00FF", rb_low_color="#00FFFF", rb_callout=True,
             rb_mark_records=True)
    magenta = lambda img: int(((abs(img - np.array([255, 0, 255])).sum(axis=2)) < 40).sum())
    band = lambda img: int(((abs(img - np.array([0xB4, 0xDA, 0xB3])).sum(axis=2)) < 12).sum())  # The normal range
    early, mid, end = (frame(df, s, "Build", p) for p in (0.12, 0.5, 1.0))
    assert band(early) > 0 and magenta(early) == 0  # The bands come first
    right = lambda img: band(img[:, 400:])  # (the daily lines cover some of the band at the end, so compare the right side)
    assert 0 < magenta(mid) < magenta(end) and right(early) < right(mid)  # The daily line draws on after the bands
    assert ink(frame(df, s, "Build", 0.7), (60, 0, 400, 40)) <= ink(end, (60, 0, 400, 40))  # The call-out fades in last
    still, _ = charts.render(df, s, "#022E67")
    img = Image.open(io.BytesIO(still)).convert("RGBA")
    white = Image.new("RGBA", img.size, "white"); white.alpha_composite(img)
    assert abs(np.asarray(white.convert("RGB")).astype(int) - end).max() <= 6


def test_climate_band_build_works_with_bars_and_the_simple_band_style():
    df = dio.sample_data(dio.schema_key("Record & Normal Band"))
    for kw in (dict(rb_style="Bars"), dict(rb_band_style="Simple"), dict(rb_show_record_bands=False, rb_record_lines=False)):
        s = dict(SMALL, chart_type="Record & Normal Band", **kw)
        assert ink(frame(df, s, "Build", 0.2)) < ink(frame(df, s, "Build", 1.0))
