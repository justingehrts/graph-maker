"""MP4 reveal videos: the chart drawn frame by frame (the same renderers as the PNG, with the reveal's progress passed
in) and piped to ffmpeg as H.264 at 29.97 fps on solid white, to sit on Max's white chart panel."""
import os
import shutil
import subprocess
import tempfile

import charts
import motion

FPS = 30000 / 1001
FPS_ARG = "30000/1001"
STYLES = {"Bar": ["Grow (staggered)", "Grow (together)", "Wipe"], "Line": ["Draw on", "Wipe"],
          "Running Total vs Normal": ["Draw on", "Wipe"], "Range Bars": ["Grow", "Wipe"],
          "Year Ranking": ["Grow", "Wipe"], "Record & Normal Band": ["Build", "Wipe"]}
ALL_STYLES = ["Grow (staggered)", "Grow (together)", "Draw on", "Grow", "Build", "Wipe"]


def styles_for(chart_type):
    """The reveals that suit a chart type; a left-to-right wipe works for any of them."""
    return STYLES.get(chart_type, ["Wipe"])


def ffmpeg_exe():
    """The ffmpeg to encode with: the one bundled with imageio-ffmpeg, else one on the PATH; None if neither."""
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


def lead_in(chart_type, style):
    """Seconds the finished context (axes, normal, bands) sits before anything moves."""
    return 0.8 if chart_type == "Running Total vs Normal" and style == "Draw on" else 0.4


def plan(chart_type, style, seconds):
    """The frames of a reveal: a list of (linear progress 0..1, counter opacity). The first frame is the context
    alone, the last is the finished chart, and the clip ends there (no hold)."""
    lead = lead_in(chart_type, style)
    total = lead + seconds
    n = max(2, round(total * FPS))
    out = []
    for k in range(n):
        t = k / (n - 1) * total
        out.append((motion.clamp((t - lead) / seconds), motion.clamp((t - 0.6) / 0.3)))
    return out


def frame_settings(s, style, p, counter_alpha, counter=True, snap=False, pos=None):
    """Chart settings for one frame: raw white RGBA with the reveal at progress `p`. `pos` is the plot area to hold
    (see `final_position`), so nothing shifts when a late label or call-out would have changed the layout."""
    shown = motion.ease_out(p) if style == "Wipe" else p  # (the other reveals ease themselves)
    anim = dict(style=style, p=shown, counter=counter, snap=snap, counter_alpha=counter_alpha)
    return dict(s, _anim=anim, _raw=True, _pos=pos)


def final_position(df, s, txt_col, style, counter=True, snap=False):
    """Where the plot sits in the finished chart: every frame is drawn in that same place."""
    out = []
    charts.render(df, dict(frame_settings(s, style, 1.0, 1.0, counter, snap), _pos_out=out), txt_col)
    return out[-1]


def render_video(df, s, txt_col, style, seconds, counter=True, snap=False, progress=None):
    """MP4 bytes of the chart revealing on, `seconds` of motion after a short lead-in. `progress(fraction)` is
    called as frames are drawn."""
    exe = ffmpeg_exe()
    if not exe:
        raise RuntimeError("ffmpeg isn't available, so the video can't be made.")
    frames = plan(s['chart_type'], style, seconds)
    w, h = int(s['width']), int(s['height'])
    pos = final_position(df, s, txt_col, style, counter, snap)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "reveal.mp4")
        cmd = [exe, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}",
               "-framerate", FPS_ARG, "-i", "-",
               "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2:color=white,scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
               "-c:v", "libx264", "-profile:v", "high", "-crf", "14", "-preset", "medium", "-r", FPS_ARG,
               "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709:fullrange=off",
               "-movflags", "+faststart", path]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            for k, (p, alpha) in enumerate(frames):
                raw, _ = charts.render(df, frame_settings(s, style, p, alpha, counter, snap, pos), txt_col)
                proc.stdin.write(raw)
                if progress: progress((k + 1) / len(frames))
            proc.stdin.close()
            err = proc.stderr.read().decode(errors="replace")
            if proc.wait() != 0:
                raise RuntimeError("ffmpeg failed: " + err.strip()[-300:])
        except BrokenPipeError:
            raise RuntimeError("ffmpeg stopped early: " + proc.stderr.read().decode(errors="replace").strip()[-300:])
        finally:
            if proc.poll() is None: proc.kill()
        with open(path, "rb") as f:
            return f.read()
