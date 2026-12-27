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

import os
import pandas as pd
try:
    from gammath_spot import gammath_utils as gut
except:
    import gammath_utils as gut

ANALYST_RATINGS_COLUMNS = ['rating', 'target_price', 'strong_buy', 'buy', 'hold', 'sell', 'strong_sell']

def get_analyst_ratings_file(tsymbol, path):
    return path / f'{tsymbol}_analyst_ratings.csv'

def get_analyst_ratings_data(tsymbol, provider, path):
    #Get analyst ratings from the provider (only for stocks the provider has them for)

    if (len(tsymbol) == 0):
        raise ValueError('Invalid symbol')

    analyst_ratings_file = get_analyst_ratings_file(tsymbol, path)

    #We only need to read analyst ratings once a day
    if (analyst_ratings_file.exists() and gut.check_if_same_day(os.stat(analyst_ratings_file))):
        return

    try:
        ratings = provider.get_analyst_ratings(tsymbol)
    except Exception as e:
        raise RuntimeError(f'No analyst ratings data ({type(e).__name__})') from None

    #One row; other keys are ignored and missing ones are saved as empty
    row = {col: (ratings or {}).get(col) for col in ANALYST_RATINGS_COLUMNS}
    if all(value is None for value in row.values()):
        raise RuntimeError('No analyst ratings data')

    pd.DataFrame([row], columns=ANALYST_RATINGS_COLUMNS).to_csv(analyst_ratings_file, index=False)
    return

#DISABLED (unused): to use it again, remove one leading # from each line of this block
#def read_analyst_ratings_data(tsymbol, path):
#    #Analyst ratings saved by the scraper (one row)
#    return pd.read_csv(get_analyst_ratings_file(tsymbol, path))
