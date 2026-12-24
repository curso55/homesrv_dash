"""Human formatting for stat tiles."""


def pct(x):
    return f"{x:.0f}%"


def _scale(value, units):
    i = 0
    n = float(value)
    while n >= 1000 and i < len(units) - 1:
        n /= 1000
        i += 1
    return f"{n:.0f} {units[i]}" if i == 0 else f"{n:.1f} {units[i]}"


def rate(bps):
    return _scale(bps, ["B/s", "KB/s", "MB/s", "GB/s"])


def mbit(bps):
    return f"{bps * 8 / 1e6:.0f} Mb/s"


def size(nbytes):
    return _scale(nbytes, ["B", "KB", "MB", "GB", "TB"])


def duration(seconds):
    s = int(seconds)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m = s // 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"
