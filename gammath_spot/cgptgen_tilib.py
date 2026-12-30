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

#The source code in file is generated using ChatGPT and Claude
#I've (Salyl Bhagwat) only made minor modifications for compatibility.

#The reason for this file. Many users have expressed problem installing talib.
#Installing from conda-forge channel resolves it but there have been some users who don't prefer that way.
import pandas as pd
import numpy as np

#Relative difference of typical prices that is only rounding noise of (high+low+close)/3
TYPICAL_PRICE_NOISE = 1e-12

def compute_bollinger_bands(prices, window=14, num_std=2):
    rolling_mean = prices.rolling(window=window).mean()
    #Bollinger bands are defined with population (not sample) standard deviation
    rolling_std = prices.rolling(window=window).std(ddof=0)

    upper_band = rolling_mean + num_std * rolling_std
    lower_band = rolling_mean - num_std * rolling_std

    return upper_band, rolling_mean, lower_band


def compute_rsi(prices, window=14):
    #Always float (output of the dtype of integer prices would truncate RSI)
    prices = np.asarray(prices, dtype=float)
    prices_len = len(prices)

    #RSI is undefined until there are window price changes
    rsi = np.full(prices_len, np.nan)
    if (prices_len <= window):
        return pd.Series(rsi)

    def get_rsi_val(up, down):
        if ((up + down) == 0):
            #Flat prices: neutral
            return 50.0
        return (100.0 * up) / (up + down)

    #deltas[i-1] is the price change of day i
    deltas = np.diff(prices)

    #First averages are simple averages of the first window changes
    seed = deltas[:window]
    up = seed[seed > 0].sum() / window
    down = -seed[seed < 0].sum() / window
    rsi[window] = get_rsi_val(up, down)

    for i in range(window+1, prices_len):
        delta = deltas[i - 1]
        if delta > 0:
            upval = delta
            downval = 0.0
        else:
            upval = 0.0
            downval = -delta

        up = (up * (window - 1) + upval) / window
        down = (down * (window - 1) + downval) / window
        rsi[i] = get_rsi_val(up, down)

    #Return in pandas series
    return pd.Series(rsi)

def compute_mfi(high_prices, low_prices, close_prices, volumes, period=14):
    assert len(high_prices) == len(low_prices) == len(close_prices) == len(volumes), "Input lists must have the same length"

    typical_prices = [(high + low + close) / 3 for high, low, close in zip(high_prices, low_prices, close_prices)]
    raw_money_flows = [typical_price * volume for typical_price, volume in zip(typical_prices, volumes)]

    prices_len = len(typical_prices)
    positive_money_flows = []
    negative_money_flows = []

    for i in range(1, prices_len):
        change = typical_prices[i] - typical_prices[i - 1]
        noise = TYPICAL_PRICE_NOISE * abs(typical_prices[i])
        if change > noise:
            positive_money_flows.append(raw_money_flows[i])
            negative_money_flows.append(0)
        elif change < -noise:
            positive_money_flows.append(0)
            negative_money_flows.append(raw_money_flows[i])
        else:
            positive_money_flows.append(0)
            negative_money_flows.append(0)

    #MFI is undefined until there are money flows of period days (0 would mean extremely oversold)
    mfi_values = np.full(prices_len, np.nan)

    #Money flows start at the second day, so money_flows[i - period : i] are of the period days ending at day i
    for i in range(period, prices_len):
        positive_money_flow_sum = sum(positive_money_flows[i - period : i])
        negative_money_flow_sum = sum(negative_money_flows[i - period : i])

        if positive_money_flow_sum == 0 and negative_money_flow_sum == 0:
            #Flat prices or no volume: neutral
            mfi = 50
        elif negative_money_flow_sum == 0:
            mfi = 100
        else:
            money_flow_ratio = positive_money_flow_sum / negative_money_flow_sum
            mfi = 100 - (100 / (1 + money_flow_ratio))

        mfi_values[i] = mfi

    #Return in pandas series
    mfi = pd.Series(mfi_values)

    return mfi
