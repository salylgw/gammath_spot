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

from datetime import date
import bisect
import pandas as pd
import numpy as np

try:
    from gammath_spot import gammath_market_time as gmt
except:
    import gammath_market_time as gmt

def get_options_signals(tsymbol, path, curr_price, df_summ):

    options_gscore = 0
    options_max_score = 0

    calls_puts_string = 'No calls, puts data'

    #Get the options data from existing file for next options expiry
    try:
        #Get the latest options expiry date
        dates_df = pd.read_csv(path / f'{tsymbol}_options_dates.csv', index_col='Unnamed: 0')

        #Next expiry date
        option_date = dates_df.at[0, '0']

        #Chain for an expiry that has already passed is stale (e.g. today's fetch failed)
        #Don't process stale data
        if (date.fromisoformat(option_date) < gmt.market_today()):
            calls_puts_string = f'Stale calls, puts data (expiry {option_date})'
        else:
            #Get the calls and puts info (saved sorted by strike price)
            df_calls = pd.read_csv(path / f'{tsymbol}_call_{option_date}.csv')
            df_puts = pd.read_csv(path / f'{tsymbol}_put_{option_date}.csv')

            if ((len(df_calls) != 0) and (len(df_puts) != 0)):

                #Calls with strike above current price
                i = bisect.bisect_right(df_calls['strike'], curr_price)
                total_bullish_open_interest = df_calls['openInterest'].iloc[i:].sum()

                #Puts with strike at or below current price
                i = bisect.bisect_right(df_puts['strike'], curr_price)
                total_bearish_open_interest = df_puts['openInterest'].iloc[:i].sum()

                if (total_bullish_open_interest > total_bearish_open_interest):
                    options_gscore += 4
                    calls_puts_string = 'Bullish'
                elif (total_bullish_open_interest < total_bearish_open_interest):
                    options_gscore -= 4
                    calls_puts_string = 'Bearish'
                else:
                    calls_puts_string = 'Neutral'

    except (OSError, KeyError, IndexError, ValueError, TypeError):
        calls_puts_string = 'No calls, puts data'

    #Just immediate options expiry data so not putting too much weight
    options_max_score += 4

    #Use short ratio to read the bullish/bearish trend
    #Add weightage for buy/sell scores
    try:
        shortRatio = df_summ['shortRatio'][0]

        #Missing short ratio is stored as 0 by the data standardizer
        if (np.isnan(shortRatio) or (shortRatio <= 0)):
            short_ratio_string = 'No short_ratio data'
        else:
            short_ratio_string = f'short_ratio:{shortRatio}'
            if (shortRatio < 3):
                options_gscore += 6
            elif (shortRatio < 6):
                options_gscore += 4
            elif (shortRatio < 10):
                options_gscore += 2
            else:
                options_gscore -= 6

    except (KeyError, IndexError, ValueError, TypeError):
        short_ratio_string = 'No short_ratio data'

    options_max_score += 6

    options_grec = f'options_gscore:{options_gscore}/{options_max_score}'
    options_signals = f'options: {short_ratio_string},{calls_puts_string},{options_grec}'

    return options_gscore, options_max_score, options_signals
