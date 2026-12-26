"""Timing curves for the reveal videos (the same curves the Reel editor's data stories use)."""


def _bezier(x1, y1, x2, y2):
    """A CSS-style cubic-bezier(x1, y1, x2, y2) easing: progress 0..1 in, eased progress 0..1 out."""
    def at(t, a, b):  # One coordinate of the curve at parameter t, with end points 0 and 1
        return 3 * a * t * (1 - t) ** 2 + 3 * b * t ** 2 * (1 - t) + t ** 3

    def ease(x):
        if x <= 0: return 0.0
        if x >= 1: return 1.0
        lo, hi = 0.0, 1.0
        for _ in range(40):  # Find the parameter whose x matches, then read off y
            mid = (lo + hi) / 2
            if at(mid, x1, x2) < x: lo = mid
            else: hi = mid
        return at((lo + hi) / 2, y1, y2)
    return ease


ease_out = _bezier(0.23, 1, 0.32, 1)       # Strong ease-out: things land softly (bars growing, wipes)
ease_in_out = _bezier(0.45, 0.05, 0.35, 1)  # Lines drawing on


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def local(p, start, length):
    """Progress 0..1 of something that starts at `start` and takes `length`, when the whole reveal is at `p`."""
    return clamp((p - start) / length) if length > 0 else float(p >= start)
