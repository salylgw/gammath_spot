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

#The source code in file is generated using ChatGPT and Claude.
#I've (Salyl Bhagwat) only made minor modifications for compatibility.

#The reason for this file. Many users have expressed problem installing talib.
#Installing from conda-forge channel resolves it but there have been some users who don't prefer that way.

import pandas as pd
import numpy as np

try:
    from gammath_spot.bardgen_tilib import compute_macd, compute_stochastic_slow
    from gammath_spot.gammath_kf_signals import kf_state_means
except:
    from bardgen_tilib import compute_macd, compute_stochastic_slow
    from gammath_kf_signals import kf_state_means

#Relative difference of typical prices that is only rounding noise of (high+low+close)/3
TYPICAL_PRICE_NOISE = 1e-12

#All functions below can be used in two ways:
#  - One-time: pass entire history without state
#  - Stateful: use return_state=True to also get the state (last returned value) for the next call and
#    pass it as state along with only the new days (e.g. next day in backtesting)
#Values are exactly the same irrespective of how the history is divided between calls.

def _get_index(prices):
    return prices.index if isinstance(prices, pd.Series) else None

def _get_tail(values, count):
    #Copy so that the state doesn't keep entire history in memory
    return values[max(len(values) - count, 0):].copy()

def compute_bollinger_bands(prices, window=14, num_std=2, state=None, return_state=False):
    #Returns upper band, middle band, lower band (and next state if return_state)
    index = _get_index(prices)
    new_prices = np.asarray(prices, dtype=float)
    new_len = len(new_prices)

    all_prices = new_prices if (state is None) else np.concatenate((state['prices_tail'], new_prices))

    #Bands are undefined until there are window prices
    mean = np.full(len(all_prices), np.nan)
    std = np.full(len(all_prices), np.nan)
    num_windows = len(all_prices) - window + 1

    if (num_windows > 0):
        #Each window is summed separately (no running sums) so there is no accumulated rounding error.
        #Differences from the first price of the window make the bands of flat prices exact.
        first_prices = all_prices[:num_windows]
        diff_sum = np.zeros(num_windows)
        for k in range(window):
            diff_sum += all_prices[k:k+num_windows] - first_prices
        window_mean = first_prices + diff_sum / window

        #Bollinger bands are defined with population (not sample) standard deviation
        sq_sum = np.zeros(num_windows)
        for k in range(window):
            sq_sum += (all_prices[k:k+num_windows] - window_mean) ** 2

        mean[window-1:] = window_mean
        std[window-1:] = np.sqrt(sq_sum / window)

    #Only new days
    start = len(all_prices) - new_len
    mean = pd.Series(mean[start:], index=index)
    std = pd.Series(std[start:], index=index)

    upper_band = mean + num_std * std
    lower_band = mean - num_std * std

    if return_state:
        return upper_band, mean, lower_band, {'prices_tail': _get_tail(all_prices, window - 1)}

    return upper_band, mean, lower_band


def compute_rsi(prices, window=14, state=None, return_state=False):
    #Returns RSI (and next state if return_state)
    index = _get_index(prices)
    #Always float (output of the dtype of integer prices would truncate RSI)
    prices = np.asarray(prices, dtype=float)
    prices_len = len(prices)

    #RSI is undefined until there are window price changes
    rsi = np.full(prices_len, np.nan)

    if (state is None):
        state = {'last_price': None, 'seed_deltas': np.array([], dtype=float), 'avg_up': None, 'avg_down': None}

    if (prices_len == 0):
        rsi = pd.Series(rsi, index=index)
        return (rsi, state) if return_state else rsi

    def get_rsi_val(up, down):
        if ((up + down) == 0):
            #Flat prices: neutral
            return 50.0
        return (100.0 * up) / (up + down)

    #The very first day has no price change
    if (state['last_price'] is None):
        deltas = np.diff(prices)
    else:
        deltas = np.diff(prices, prepend=state['last_price'])

    #deltas[i-first_day] is the price change of day i
    first_day = prices_len - len(deltas)
    up = state['avg_up']
    down = state['avg_down']
    seed_deltas = state['seed_deltas']

    if (up is None):
        missing_deltas = window - len(seed_deltas)
        seed_deltas = np.concatenate((seed_deltas, deltas[:missing_deltas]))
        deltas = deltas[missing_deltas:]
        first_day += missing_deltas

        if (len(seed_deltas) == window):
            #First averages are simple averages of the first window changes
            up = float(seed_deltas[seed_deltas > 0].sum() / window)
            down = float(-seed_deltas[seed_deltas < 0].sum() / window)
            rsi[first_day-1] = get_rsi_val(up, down)
            seed_deltas = np.array([], dtype=float)

    #Python floats are faster than numpy scalars in the loop (there are no deltas left if averages aren't available yet)
    for i, delta in enumerate(deltas.tolist(), start=first_day):
        if delta > 0:
            upval = delta
            downval = 0.0
        else:
            upval = 0.0
            downval = -delta

        up = (up * (window - 1) + upval) / window
        down = (down * (window - 1) + downval) / window
        rsi[i] = get_rsi_val(up, down)

    next_state = {'last_price': float(prices[-1]), 'seed_deltas': seed_deltas, 'avg_up': up, 'avg_down': down}

    rsi = pd.Series(rsi, index=index)
    return (rsi, next_state) if return_state else rsi


def compute_mfi(high_prices, low_prices, close_prices, volumes, period=14, state=None, return_state=False):
    #Returns MFI (and next state if return_state)
    assert len(high_prices) == len(low_prices) == len(close_prices) == len(volumes), "Input lists must have the same length"

    index = _get_index(close_prices)
    typical_prices = (np.asarray(high_prices, dtype=float) + np.asarray(low_prices, dtype=float) + np.asarray(close_prices, dtype=float)) / 3
    raw_money_flows = typical_prices * np.asarray(volumes, dtype=float)
    prices_len = len(typical_prices)

    #MFI is undefined until there are money flows of period days (0 would mean extremely oversold)
    mfi = np.full(prices_len, np.nan)

    if (state is None):
        no_flows = np.array([], dtype=float)
        state = {'last_typical_price': None, 'positive_flows_tail': no_flows, 'negative_flows_tail': no_flows}

    if (prices_len == 0):
        mfi = pd.Series(mfi, index=index)
        return (mfi, state) if return_state else mfi

    #The very first day has no money flow (no price change)
    if (state['last_typical_price'] is None):
        changes = np.diff(typical_prices)
    else:
        changes = np.diff(typical_prices, prepend=state['last_typical_price'])

    first_day = prices_len - len(changes)
    noise = TYPICAL_PRICE_NOISE * np.abs(typical_prices[first_day:])
    flows = raw_money_flows[first_day:]
    positive_flows = np.concatenate((state['positive_flows_tail'], np.where(changes > noise, flows, 0.0)))
    negative_flows = np.concatenate((state['negative_flows_tail'], np.where(changes < -noise, flows, 0.0)))

    num_windows = len(positive_flows) - period + 1
    if (num_windows > 0):
        #Money flows of the period days ending at each day
        positive_sum = np.zeros(num_windows)
        negative_sum = np.zeros(num_windows)
        for k in range(period):
            positive_sum += positive_flows[k:k+num_windows]
            negative_sum += negative_flows[k:k+num_windows]

        with np.errstate(divide='ignore', invalid='ignore'):
            values = 100 - (100 / (1 + positive_sum / negative_sum))

        values[negative_sum == 0] = 100
        #Flat prices or no volume: neutral
        values[(positive_sum == 0) & (negative_sum == 0)] = 50
        #Tail has less than period days so all of these are for new days
        mfi[prices_len-num_windows:] = values

    next_state = {'last_typical_price': float(typical_prices[-1]),
                  'positive_flows_tail': _get_tail(positive_flows, period - 1),
                  'negative_flows_tail': _get_tail(negative_flows, period - 1)}

    mfi = pd.Series(mfi, index=index)
    return (mfi, next_state) if return_state else mfi


class TIHistory:
    """
    RSI, MFI, Bollinger bands, MACD, slow stochastic and Kalman filter state means of a growing price history. Values of each day are computed only once (when appended)
    and shared by all history windows that include that day.
    RSI, MACD and Kalman filter depend on where the history starts, so always start with the first day of the saved history. Otherwise,
    gScores of the same day will not be the same in analyzer, historian and incremental historian runs.
    """

    def __init__(self):
        self.rsi_state = None
        self.mfi_state = None
        self.bb_state = None
        self.macd_state = None
        self.stoch_state = None
        self.kf_state = None
        no_values = np.array([], dtype=float)
        self.values = {'rsi': no_values, 'mfi': no_values, 'ub': no_values, 'mb': no_values, 'lb': no_values,
                       'macd': no_values, 'macd_signal': no_values, 'macd_hist': no_values, 'slowk': no_values, 'slowd': no_values,
                       'kf': no_values}

    def append(self, df):
        #df: days following the ones already appended
        new_values = {}
        new_values['rsi'], self.rsi_state = compute_rsi(df.Close, state=self.rsi_state, return_state=True)
        new_values['mfi'], self.mfi_state = compute_mfi(df.High, df.Low, df.Close, df.Volume, state=self.mfi_state, return_state=True)
        new_values['ub'], new_values['mb'], new_values['lb'], self.bb_state = compute_bollinger_bands(df.Close, state=self.bb_state, return_state=True)
        new_values['macd'], new_values['macd_signal'], new_values['macd_hist'], self.macd_state = compute_macd(df.Close, state=self.macd_state, return_state=True)
        new_values['slowk'], new_values['slowd'], self.stoch_state = compute_stochastic_slow(df.High, df.Low, df.Close, state=self.stoch_state, return_state=True)
        new_values['kf'], _, self.kf_state = kf_state_means(df.Close, state=self.kf_state, return_state=True)

        for name, values in new_values.items():
            self.values[name] = np.concatenate((self.values[name], np.asarray(values)))

    def get_window_indicators(self, start_index, end_index):
        #Indicators (0-indexed) of days start_index to end_index-1. Pass these to GSA.do_stock_history_analysis()
        window = {name: pd.Series(values[start_index:end_index]) for name, values in self.values.items()}
        return {'rsi': window['rsi'], 'mfi': window['mfi'], 'bbands': (window['ub'], window['mb'], window['lb']),
                'macd': (window['macd'], window['macd_signal'], window['macd_hist']), 'stoch': (window['slowk'], window['slowd']),
                'kf': window['kf']}
