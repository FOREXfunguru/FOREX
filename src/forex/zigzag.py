"""Peak/valley (zigzag) detection on a price series.

Pure-Python replacement for the two functions this package used from the
third-party ZigZag package, which has no installable release for recent
Python versions. The output matches ``zigzag.peak_valley_pivots`` and
``zigzag.pivots_to_modes``.

A pivot is marked when the price has moved by at least the given relative
threshold away from the last extreme: ``1`` marks a peak, ``-1`` a valley
and ``0`` anything else.

This module reimplements the algorithm of ZigZag
(https://github.com/jbn/ZigZag), which is distributed under the following
licence:

Copyright (c) 2014, John Bjorn Nelson

All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice,
   this list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its contributors
   may be used to endorse or promote products derived from this software
   without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
"""
import numpy as np

PEAK = 1
VALLEY = -1


def _initial_pivot(X: np.ndarray, up_thresh: float,
                   down_thresh: float) -> int:
    """Decide whether the first point of X is a peak or a valley.

    Scan forward until the series has risen by 'up_thresh' from its lowest
    point so far, or fallen by 'down_thresh' from its highest point so far.
    """
    lowest, lowest_ix = X[0], 0
    highest, highest_ix = X[0], 0
    for ix in range(1, len(X)):
        x = X[ix]
        if x / lowest >= 1 + up_thresh:
            return VALLEY if lowest_ix == 0 else PEAK
        if x / highest <= 1 + down_thresh:
            return PEAK if highest_ix == 0 else VALLEY
        if x > highest:
            highest, highest_ix = x, ix
        if x < lowest:
            lowest, lowest_ix = x, ix
    return VALLEY if X[0] < X[-1] else PEAK


def peak_valley_pivots(X, up_thresh: float, down_thresh: float) -> np.ndarray:
    """Find the peaks and valleys in a series.

    Args:
        X: 1-D sequence of prices.
        up_thresh: Minimum relative rise from a valley to mark it,
                   e.g. 0.02 for 2%.
        down_thresh: Minimum relative fall from a peak to mark it. Must be
                     negative or zero, e.g. -0.02.

    Returns:
        Integer array the same length as X with 1 at peaks, -1 at valleys
        and 0 elsewhere. The first and last points are always marked.
    """
    if down_thresh > 0:
        raise ValueError("The down_thresh must be negative.")

    X = np.asarray(X, dtype=float)
    n = len(X)
    pivots = np.zeros(n, dtype=int)
    if n == 0:
        return pivots

    first = _initial_pivot(X, up_thresh, down_thresh)
    pivots[0] = first
    trend = -first                 # direction we are currently moving in
    extreme, extreme_ix = X[0], 0  # most extreme point of the current leg

    for ix in range(1, n):
        x = X[ix]
        change = x / extreme
        if trend == VALLEY:
            if change >= 1 + up_thresh:
                pivots[extreme_ix] = VALLEY
                trend = PEAK
                extreme, extreme_ix = x, ix
            elif x < extreme:
                extreme, extreme_ix = x, ix
        else:
            if change <= 1 + down_thresh:
                pivots[extreme_ix] = PEAK
                trend = VALLEY
                extreme, extreme_ix = x, ix
            elif x > extreme:
                extreme, extreme_ix = x, ix

    if extreme_ix == n - 1:
        pivots[extreme_ix] = trend
    elif pivots[n - 1] == 0:
        pivots[n - 1] = -trend

    return pivots


def pivots_to_modes(pivots) -> np.ndarray:
    """Label each point with the direction of the leg it belongs to.

    Args:
        pivots: Output of 'peak_valley_pivots'.

    Returns:
        Integer array the same length as 'pivots': 1 for points on a leg
        rising towards a peak and -1 for points on a leg falling towards a
        valley. The first point keeps its pivot value.
    """
    pivots = np.asarray(pivots)
    modes = np.zeros(len(pivots), dtype=int)
    if len(pivots) == 0:
        return modes

    modes[0] = pivots[0]
    mode = -pivots[0]
    for ix in range(1, len(pivots)):
        modes[ix] = mode
        if pivots[ix] != 0:
            mode = -pivots[ix]
    return modes
