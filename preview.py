"""A sample Max graphic: the chart (and legend) placed on the blue backplate under the banner, as they sit on air.

The backplate and logo are cut from the stills of finished graphics; the panel positions below were measured from
them (1920 x 1080 frame, white chart panel at 88, 199, legend bar 11 px below it)."""
import io
import os

from PIL import Image, ImageDraw, ImageFont
import matplotlib.font_manager as fm

import charts

HERE = os.path.dirname(os.path.abspath(__file__))
FRAME = (1920, 1080)
LEFT, BANNER_TOP, BANNER_H = 88, 31, 141  # The white banner runs the full panel width, 1744 px
PANEL_TOP, PANEL_W_MAX = 199, 1744
LEGEND_GAP, LEGEND_BAR_MIN = 11, 55
NAVY = (2, 46, 103)
TITLE = "SAMPLE PREVIEW"


def _title_font(px):
    """Proxima Nova Extrabold, as on the banner titles (the app's data font)."""
    return ImageFont.truetype(fm.findfont(charts._font("data")), px)


def _on_white(png):
    img = Image.open(io.BytesIO(png)).convert("RGBA")
    bg = Image.new("RGBA", img.size, "white")
    bg.alpha_composite(img)
    return bg


def max_preview(chart_png, legend_png=None):
    """PNG bytes of a 1920 x 1080 frame with the chart on its white panel and the legend in its bar below it."""
    frame = Image.open(os.path.join(HERE, "assets", "max_backplate.jpg")).convert("RGBA")
    draw = ImageDraw.Draw(frame)
    draw.rectangle((LEFT, BANNER_TOP, LEFT + PANEL_W_MAX - 1, BANNER_TOP + BANNER_H - 1), fill="white")
    frame.alpha_composite(Image.open(os.path.join(HERE, "assets", "max_logo.png")).convert("RGBA"), (110, 42))
    font = _title_font(88)  # Capitals about 62 px tall, like the banner titles
    box = draw.textbbox((0, 0), TITLE, font=font)
    draw.text((1175 - (box[0] + box[2]) / 2, BANNER_TOP + BANNER_H / 2 - (box[1] + box[3]) / 2), TITLE, font=font, fill=NAVY)

    chart = _on_white(chart_png)
    scale = min(1.0, PANEL_W_MAX / chart.width, 680 / chart.height)  # An odd canvas size is shown scaled to fit the panel
    if scale < 1:
        chart = chart.resize((round(chart.width * scale), round(chart.height * scale)), Image.LANCZOS)
    frame.alpha_composite(chart, (LEFT, PANEL_TOP))
    if legend_png:
        legend = Image.open(io.BytesIO(legend_png)).convert("RGBA")
        if scale < 1: legend = legend.resize((round(legend.width * scale), round(legend.height * scale)), Image.LANCZOS)
        top = PANEL_TOP + chart.height + LEGEND_GAP
        bar_h = max(LEGEND_BAR_MIN, legend.height)
        draw.rectangle((LEFT, top, LEFT + chart.width - 1, top + bar_h - 1), fill="white")
        frame.alpha_composite(legend, (LEFT + max(0, (chart.width - legend.width) // 2), top + (bar_h - legend.height) // 2))
    out = io.BytesIO()
    frame.convert("RGB").save(out, format="PNG")
    return out.getvalue()
