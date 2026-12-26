"""The sample Max graphic (chart and legend on the backplate under a SAMPLE PREVIEW banner)."""
import io

import numpy as np
import pandas as pd
from PIL import Image

import charts
import data_io as dio
import preview
from test_charts import BASE, legend_of


def frame(width=1744, height=648, with_legend=True, ct="Record & Normal Band"):
    df, s = legend_of(ct, width=width, height=height)
    chart, _ = charts.render(df, s, "#022E67")
    legend = charts.render_legend(df, s, "#022E67") if with_legend else None
    return Image.open(io.BytesIO(preview.max_preview(chart, legend))).convert("RGB"), s


def white(img, box):
    return bool((np.asarray(img.crop(box)) == 255).all())


def test_frame_is_a_full_hd_graphic_with_banner_panel_and_legend_bar():
    img, s = frame()
    assert img.size == (1920, 1080)
    assert white(img, (700, 40, 710, 60)) and white(img, (88, 860, 100, 900))  # Banner and the legend bar are white
    assert img.getpixel((20, 500))[2] > img.getpixel((20, 500))[0]  # The blue backplate shows around them
    assert img.getpixel((1900, 1000))[0] < 40  # Darker at the bottom, as on air


def test_partial_panel_leaves_backplate_on_the_right():
    img, _ = frame(width=1352)
    assert img.getpixel((1600, 500))[2] > 100 and img.getpixel((1600, 500))[0] < 60  # Blue, not a white panel
    assert white(img, (1400, 860, 1430, 866)) and not white(img, (1460, 860, 1490, 866))  # The bar is as wide as the panel (1352)


def test_legend_bar_grows_for_a_wrapped_legend_and_is_left_out_without_one():
    one_row, _ = frame(ct="Running Total vs Normal")
    wrapped, _ = frame(width=1120)  # Climate band at a narrow width wraps onto more rows
    assert not white(wrapped, (700, 1000, 710, 1010)) or wrapped.getpixel((600, 1000)) != one_row.getpixel((600, 1000))
    plain, _ = frame(with_legend=False)
    assert not white(plain, (88, 860, 100, 900))  # No bar when there is no legend


def test_an_oversized_canvas_is_scaled_to_fit_the_panel():
    df = pd.DataFrame({"Label": ["Mon", "Tue"], "Value 1": [1, 2], "Value 2": [None] * 2})
    chart, _ = charts.render(df, dict(BASE, chart_type="Bar", width=1920, height=1080), "#022E67")
    img = Image.open(io.BytesIO(preview.max_preview(chart))).convert("RGB")
    assert img.size == (1920, 1080) and img.getpixel((1900, 1070))[0] < 60  # Nothing spills past the frame
