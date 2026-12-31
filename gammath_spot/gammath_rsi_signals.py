# Author: Salyl Bhagwat, Gammath Works
# Copyright (c) 2021-Present, Salyl Bhagwat, Gammath Works
# All Rights Reserved
#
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

__author__ = 'Salyl Bhagwat'
__copyright__ = 'Copyright (c) 2021-Present, Salyl Bhagwat, Gammath Works'

import pandas as pd
from pathlib import Path
import numpy as np
try:
    from gammath_spot import gammath_utils as gut
except:
    import gammath_utils as gut
#If you want to use talib, you might need to use conda
#and use conda install -c conda-forge ta-lib
#from talib import RSI
try:
    from gammath_spot.cgptgen_tilib import compute_rsi
except:
    from cgptgen_tilib import compute_rsi

def get_day_counts(at_level):
    #Returns lengths of all streaks of consecutive days at the level and length of the current streak (0 if not at the level)
    if (not at_level[-1]):
        #Statistics are only needed for the current streak
        return None, 0

    padded = np.concatenate(([False], at_level, [False]))
    #Streaks start and end where the value changes
    changes = np.flatnonzero(padded[1:] != padded[:-1])
    day_counts = pd.Series(changes[1::2] - changes[::2], dtype=float)
    return day_counts, day_counts.iloc[-1]

#Micro gScore for RSI indicator
def get_rsi_signals(tsymbol, df, path, rsi=None):
    #rsi: precomputed RSI of df (see TIHistory in cgptgen_tilib); computed here when not provided

#    RSI_TIME_PERIOD = 14
    RSI_OVERSOLD_LEVEL = 30
    RSI_OVERBOUGHT_LEVEL = 70

    rsi_gscore = 0
    rsi_max_score = 0
    rsi_signals = ''
    curr_count_quantile_str = ''

    try:
#        rsi = RSI(df.Close, timeperiod=RSI_TIME_PERIOD)
        if (rsi is None):
            rsi = compute_rsi(df.Close)
    except:
        raise RuntimeError('RSI call failed')

    rsi_len = len(rsi)
    if (rsi_len <= 0):
        raise ValueError('Invalid length of RSI data')

    curr_rsi = rsi[rsi_len-1]
    prev_rsi = rsi[rsi_len-2]

    if (curr_rsi < prev_rsi):
        rsi_direction = 'falling'
    elif (curr_rsi > prev_rsi):
        rsi_direction = 'rising'
    else:
        rsi_direction = 'direction_unclear'

    #Get the RSI mean for reference to check for average RSI
    rsi_mean = rsi.mean()
    if (curr_rsi < rsi_mean):
        rsi_avg = 'below average'
        rsi_gscore += 2
        if (rsi_direction != 'falling'):
            rsi_gscore += 2
    elif (curr_rsi > rsi_mean):
        rsi_avg = 'above average'
        rsi_gscore -= 4
    else:
        rsi_avg = 'average'

    rsi_max_score += 4

    #Higher weights when oversold or overbought
    #Score is calculated after checking percentile for number of days oversold/overbought
    if (curr_rsi <= RSI_OVERSOLD_LEVEL):
        rsi_lvl = 'oversold'
    elif (curr_rsi >= RSI_OVERBOUGHT_LEVEL):
        rsi_lvl = 'overbought'
    else:
        rsi_lvl = 'normal'

    #Get oversold and overbought number of days stats
    rsi_na = rsi.to_numpy()
    rsi_os_count_series, curr_oversold_count = get_day_counts(rsi_na <= RSI_OVERSOLD_LEVEL)
    rsi_ob_count_series, curr_overbought_count = get_day_counts(rsi_na >= RSI_OVERBOUGHT_LEVEL)

    if (curr_oversold_count > 0):
        #Get percentile values for oversold days count
        bp, mp, tp = gut.get_quartiles(rsi_os_count_series.to_numpy())

        if (curr_oversold_count < mp):
            curr_count_quantile_str = 'oversold day-count in bottom half'

        if (curr_oversold_count >= bp):
            rsi_gscore += 1

        if (curr_oversold_count >= mp):
            rsi_gscore += 2
            curr_count_quantile_str = 'oversold day-count in middle quantile'

        if (curr_oversold_count >= tp):
            rsi_gscore += 3
            curr_count_quantile_str = 'oversold day-count in top quantile'

    elif (curr_overbought_count > 0):
        #Get percentile values for overbought days count
        bp, mp, tp = gut.get_quartiles(rsi_ob_count_series.to_numpy())

        if (curr_overbought_count < mp):
            curr_count_quantile_str = 'overbought day-count in bottom half'

        if (curr_overbought_count >= bp):
            rsi_gscore -= 1

        if (curr_overbought_count >= mp):
            rsi_gscore -= 2
            curr_count_quantile_str = 'overbought day-count in middle quantile'

        if (curr_overbought_count >= tp):
            rsi_gscore -= 3
            curr_count_quantile_str = 'overbought day-count in top quantile'

    rsi_max_score += 6

    rsi_grec = f'rsi_gscore:{rsi_gscore}/{rsi_max_score}'
    rsi_signals = f'rsi: {rsi_avg},{rsi_lvl},{rsi_direction},{curr_count_quantile_str},{rsi_grec}'

    #Return RSI data in a dataframe for plotting charts with date as index
    rsi_df = pd.DataFrame({'RSI': rsi})
    rsi_df = rsi_df.set_index(df.Date)

    return rsi_df, rsi_gscore, rsi_max_score, rsi_signals
