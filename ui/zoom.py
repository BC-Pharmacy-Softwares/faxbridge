ZOOM_STEPS = (25, 50, 75, 100, 125, 150, 200, 300, 400)


def next_zoom(current_percent: float, direction: int) -> int:
    """The next zoom step above (direction > 0) or below the current zoom percentage."""
    if direction > 0:
        return next((z for z in ZOOM_STEPS if z > current_percent + 1), ZOOM_STEPS[-1])
    return next((z for z in reversed(ZOOM_STEPS) if z < current_percent - 1), ZOOM_STEPS[0])
