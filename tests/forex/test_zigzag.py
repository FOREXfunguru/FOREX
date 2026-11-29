import numpy as np
import pytest

from forex.zigzag import peak_valley_pivots, pivots_to_modes


def test_peak_valley_pivots_marks_turns():
    # up 10%, down ~18%, up ~22%
    X = [100, 105, 110, 100, 90, 100, 110]
    pivots = peak_valley_pivots(X, 0.05, -0.05)
    assert pivots.tolist() == [-1, 0, 1, 0, -1, 0, 1]


def test_peak_valley_pivots_ignores_small_moves():
    X = [100, 101, 100.5, 101.5, 101]
    pivots = peak_valley_pivots(X, 0.05, -0.05)
    # no move reaches 5%: only the end points are marked. The last point is
    # marked against the current (rising) trend, as the ZigZag package does.
    assert pivots.tolist() == [-1, 0, 0, 0, -1]


def test_peak_valley_pivots_rejects_positive_down_thresh():
    with pytest.raises(ValueError):
        peak_valley_pivots([1, 2, 3], 0.02, 0.02)


def test_pivots_to_modes():
    pivots = np.array([-1, 0, 1, 0, -1, 0, 1])
    assert pivots_to_modes(pivots).tolist() == [-1, 1, 1, -1, -1, 1, 1]


def test_empty_input():
    assert peak_valley_pivots([], 0.02, -0.02).tolist() == []
    assert pivots_to_modes([]).tolist() == []
