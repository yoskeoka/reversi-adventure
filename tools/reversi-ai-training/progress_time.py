"""Formatting for human-readable long-running batch elapsed times."""
from __future__ import annotations

import math


def format_elapsed(seconds: float) -> str:
    """Format elapsed seconds, discarding fractions and retaining useful units."""
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("elapsed seconds must be a finite non-negative number")

    remaining = int(seconds)
    if remaining < 60:
        return f"{remaining}s"

    minutes, second = divmod(remaining, 60)
    if minutes < 60:
        return f"{minutes}m{second:02d}s"

    hours, minute = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h{minute:02d}m{second:02d}s"

    days, hour = divmod(hours, 24)
    return f"{days}d{hour:02d}h{minute:02d}m{second:02d}s"
