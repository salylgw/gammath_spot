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

SENTIMENTS_COLUMNS = ['date', 'count', 'normalized']

def get_sentiments_file(tsymbol, path):
    return path / f'{tsymbol}_sentiments.csv'

def get_sentiments_data(tsymbol, provider, path):

    #Get daily sentimentz data from the provider (only for providers that support it)

    if (len(tsymbol) == 0):
        raise ValueError('Invalid symbol')

    sentiments_file = get_sentiments_file(tsymbol, path)

    #We only need to read sentiment data once a day
    if (sentiments_file.exists() and gut.check_if_same_day(os.stat(sentiments_file))):
        return

    try:
        df = provider.get_sentiments(tsymbol)
    except Exception as e:
        raise RuntimeError(f'No sentiment data ({type(e).__name__})') from None

    if ((df is None) or (len(df) == 0)):
        raise RuntimeError('No sentiment data')

    df = pd.DataFrame(df)
    missing = [col for col in SENTIMENTS_COLUMNS if col not in df.columns]
    if missing:
        raise RuntimeError(f'Sentiment data missing columns {missing}')

    df[SENTIMENTS_COLUMNS].sort_values('date').reset_index(drop=True).to_csv(sentiments_file, index=False)

    return

def read_sentiments_data(tsymbol, path):
    #Sentiment data saved by the scraper (dates kept as 'YYYY-MM-DD' strings)
    return pd.read_csv(get_sentiments_file(tsymbol, path), dtype={'date': str})
