import math
from typing import Tuple


_PREFIX_THRESHOLDS = (1e-9, 1e-6, 1e-3, 1.0, 1e3, 1e6, 1e9, 1e12, 1e15)


def dbm(w):
    """Convert power in watts to dBm. Returns -inf for non-positive power."""
    return 10 * math.log10(w / 1e-3) if w and w > 0 else float("-inf")


def humanize(x: float) -> Tuple[float, str]:
    """Human-readable representation of numerical value
    Returns scaled value and metric prefix
    """
    magnitude = abs(x)
    if magnitude < 1e-9:
        exponent = -4
    elif not magnitude < 1e15:
        exponent = 5
    else:
        exponent = math.floor(math.log10(magnitude) / 3)
        # log10 can round a value just below a threshold up to it.
        if magnitude < _PREFIX_THRESHOLDS[exponent + 3]:
            exponent -= 1
    prefix = ("p", "n", "µ", "m", "", "K", "M", "G", "T", "E")[exponent + 4]
    return x * 10.0 ** (-3 * exponent), prefix
