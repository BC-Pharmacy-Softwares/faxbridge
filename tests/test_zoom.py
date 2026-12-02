from ui.zoom import ZOOM_STEPS, next_zoom


def test_zoom_in_from_fit_goes_to_next_step_up():
    assert next_zoom(62.4, +1) == 75
    assert next_zoom(100, +1) == 125


def test_zoom_out_goes_to_next_step_down():
    assert next_zoom(62.4, -1) == 50
    assert next_zoom(100, -1) == 75


def test_zoom_stops_at_the_ends():
    assert next_zoom(ZOOM_STEPS[-1], +1) == ZOOM_STEPS[-1]
    assert next_zoom(ZOOM_STEPS[0], -1) == ZOOM_STEPS[0]
    assert next_zoom(900, +1) == ZOOM_STEPS[-1]
    assert next_zoom(5, -1) == ZOOM_STEPS[0]
