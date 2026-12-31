# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

#The source code in file is generated using Bard and Claude.
#I've (Salyl Bhagwat) only made minor modifications (for compatibility and to make it work with Gammath SPOT)
#Please note that is experimental, barely tested and work-in-progress.

import numpy as np
import pandas as pd

#All functions below can be used in two ways:
#  - One-time: pass entire history without state
#  - Stateful: use return_state=True to also get the state (last returned value) for the next call and
#    pass it as state along with only the new days (e.g. next day in backtesting)
#Values are exactly the same irrespective of how the history is divided between calls.

def _ewm_mean(values, span, state=None):
    #Same as pandas ewm(span=span, min_periods=span).mean() but can be continued. Returns averages and next state
    decay = 1 - 1 / (1 + (span - 1) / 2)

    #avg: average so far (None until there is a value), weight: total weight of the values in it, count: number of values in it
    avg, weight, count = (None, 1.0, 0) if (state is None) else state

    averages = np.full(len(values), np.nan)

    #Python floats are faster than numpy scalars in the loop
    for i, value in enumerate(values.tolist()):
        #NaN is not equal to itself
        is_valid = (value == value)

        if (avg is None):
            if is_valid:
                avg = value
                count = 1
        else:
            weight *= decay
            if is_valid:
                #Average of equal values is exact
                if (avg != value):
                    avg = (weight * avg + value) / (weight + 1.0)
                weight += 1.0
                count += 1

        if (count >= span):
            averages[i] = avg

    return averages, (avg, weight, count)

def _rolling(func, tail, new_values, window):
    #Combines (func: e.g. np.add) values of the window days ending at each new day. Returns these and the tail for the next call
    #tail: up to window-1 values before the new ones
    #Each window is computed separately (no running sums) so there is no accumulated rounding error
    all_values = np.concatenate((tail, new_values))
    result = np.full(len(new_values), np.nan)
    num_windows = len(all_values) - window + 1

    if (num_windows > 0):
        combined = all_values[:num_windows].copy()
        for k in range(1, window):
            func(combined, all_values[k:k+num_windows], out=combined)

        #Tail has less than window days so all of these are for new days
        result[len(new_values)-num_windows:] = combined

    #Copy so that the state doesn't keep entire history in memory
    return result, all_values[max(len(all_values) - (window - 1), 0):].copy()

def compute_macd(prices, slow=26, fast=12, signal=9, state=None, return_state=False):
    #Returns MACD, signal line, MACD histogram (and next state if return_state)
    if (state is None):
        state = {'fast_ema': None, 'slow_ema': None, 'signal_ema': None}

    new_prices = prices.to_numpy(dtype=float)
    fast_ema, fast_state = _ewm_mean(new_prices, fast, state['fast_ema'])
    slow_ema, slow_state = _ewm_mean(new_prices, slow, state['slow_ema'])

    macd = fast_ema - slow_ema

    signal_line, signal_state = _ewm_mean(macd, signal, state['signal_ema'])

    macd = pd.Series(macd, index=prices.index)
    signal_line = pd.Series(signal_line, index=prices.index)
    macd_hist = macd - signal_line

    if return_state:
        return macd, signal_line, macd_hist, {'fast_ema': fast_state, 'slow_ema': slow_state, 'signal_ema': signal_state}

    return macd, signal_line, macd_hist


def compute_stochastic_slow(high, low, close, slow_k_period=3, slow_d_period=3, fastk_period=14, state=None, return_state=False):
    #Returns slow K, slow D (and next state if return_state)
    if (state is None):
        no_values = np.array([], dtype=float)
        state = {'high_tail': no_values, 'low_tail': no_values, 'fast_k_tail': no_values, 'slow_k_tail': no_values}

    #Get lowest low and highest high over fast k period
    lowest_low, low_tail = _rolling(np.minimum, state['low_tail'], low.to_numpy(dtype=float), fastk_period)
    highest_high, high_tail = _rolling(np.maximum, state['high_tail'], high.to_numpy(dtype=float), fastk_period)

    #Undefined if there is no price range
    price_range = highest_high - lowest_low
    price_range[price_range == 0] = np.nan
    fast_k = (close.to_numpy(dtype=float) - lowest_low) / price_range * 100

    #Get slow K and slow D
    slow_k, fast_k_tail = _rolling(np.add, state['fast_k_tail'], fast_k, slow_k_period)
    slow_k /= slow_k_period
    slow_d, slow_k_tail = _rolling(np.add, state['slow_k_tail'], slow_k, slow_d_period)
    slow_d /= slow_d_period

    slow_k = pd.Series(slow_k, index=close.index)
    slow_d = pd.Series(slow_d, index=close.index)

    if return_state:
        return slow_k, slow_d, {'high_tail': high_tail, 'low_tail': low_tail, 'fast_k_tail': fast_k_tail, 'slow_k_tail': slow_k_tail}

    return slow_k, slow_d
