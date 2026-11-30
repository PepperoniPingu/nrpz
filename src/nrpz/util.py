import math
from typing import Tuple


def dbm(w):
    """Convert power in watts to dBm. Returns -inf for non-positive power."""
    return 10 * math.log10(w / 1e-3) if w and w > 0 else float("-inf")


def humanize(x: float) -> Tuple[float, str]:
    """Human-readable representation of numerical value
    Returns scaled value and metric prefix
    """
    magnitude = abs(x)
    if magnitude < 1e-9:
        return x * 1e12, 'p'
    if magnitude < 1e-6:
        return x * 1e9, 'n'
    if magnitude < 1e-3:
        return x * 1e6, 'µ'
    if magnitude < 1e0:
        return x * 1e3, 'm'
    if magnitude < 1e3:
        return x, ''
    if magnitude < 1e6:
        return x * 1e-3, 'K'
    if magnitude < 1e9:
        return x * 1e-6, 'M'
    if magnitude < 1e12:
        return x * 1e-9, 'G'
    if magnitude < 1e15:
        return x * 1e-12, 'T'

    return x * 1e-15, 'E'
