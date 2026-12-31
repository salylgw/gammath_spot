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

#Micro gScore for stochastic oscillator
import pandas as pd
#from talib import STOCH
try:
    from gammath_spot.bardgen_tilib import compute_stochastic_slow
except:
    from bardgen_tilib import compute_stochastic_slow

def get_stochastics_slow_signals(tsymbol, df, stoch=None):
    #stoch: precomputed (slow K, slow D) of df (see TIHistory in cgptgen_tilib); computed here when not provided

#    STOCH_FAST_PERIOD = 14
#    STOCH_SLOW_PERIOD = 3
    STOCH_OVERSOLD_LEVEL = 20
    STOCH_OVERBOUGHT_LEVEL = 80

    stoch_gscore = 0
    stoch_max_score = 0
    stoch_slow_signals = ''
    stoch_lvl = ''


    try:
#        slowk, slowd = STOCH(df.High, df.Low, df.Close, fastk_period=STOCH_FAST_PERIOD, slowk_period=STOCH_SLOW_PERIOD, slowk_matype=0, slowd_period=STOCH_SLOW_PERIOD, slowd_matype=0)
        slowk, slowd = compute_stochastic_slow(df.High, df.Low, df.Close) if (stoch is None) else stoch
    except:
        raise RuntimeError('Stochastics data generation failed')

    stoch_len = len(slowd)

    if (stoch_len <= 0):
        raise ValueError('Stochastics data length error')

    stoch_d_curr_val = slowd[stoch_len-1]

    slowd_mean = slowd.mean()

    if (stoch_d_curr_val < slowd_mean):
        stoch_lvl = 'below average'
        stoch_gscore += 4
    elif (stoch_d_curr_val > slowd_mean):
        stoch_lvl = 'above average'
        stoch_gscore -= 4
    else:
        stoch_lvl = 'average'

    stoch_max_score += 4

    #Check for stochastic oversold/overbought levels
    if (stoch_d_curr_val <= STOCH_OVERSOLD_LEVEL):
        stoch_lvl = 'oversold'
        stoch_gscore += 6
    elif (stoch_d_curr_val >= STOCH_OVERBOUGHT_LEVEL):
        stoch_lvl = 'overbought'
        stoch_gscore -= 6

    stoch_max_score += 6

    last_crossover_index = 0

    #Numpy arrays for fast element access in the loop
    slowk_na = slowk.to_numpy()
    slowd_na = slowd.to_numpy()
    for i in range(stoch_len-1):
        #Detect crossovers
        if (((slowk_na[i] < slowd_na[i]) and (slowk_na[i+1] > slowd_na[i+1])) or ((slowk_na[i] > slowd_na[i]) and (slowk_na[i+1] < slowd_na[i+1]))):
            last_crossover_index = i+1

    #Get crossover date
    stoch_crossover_date = df['Date'][last_crossover_index]

    #Keep slowd value for reference
    stoch_slowd = round(slowd[stoch_len-1], 3)

    stoch_grec = f'stoch_gscore:{stoch_gscore}/{stoch_max_score}'

    stoch_slow_signals = f'stochs: {stoch_lvl},slowd:{stoch_slowd},l_xovr_date:{stoch_crossover_date},{stoch_grec}'

    #Return slowk and slowd in a dataframe for plotting charts with date as index
    stoch_df = pd.DataFrame({'SLOWK': slowk, 'SLOWD': slowd})
    stoch_df = stoch_df.set_index(df.Date)

    return stoch_df, stoch_gscore, stoch_max_score, stoch_slow_signals
