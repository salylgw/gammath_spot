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

import warnings

#Pandas4Warning only exists in pandas 3.x (Python 3.11+); skip the filter on older pandas
try:
    from pandas.errors import Pandas4Warning
    warnings.filterwarnings('ignore', category=Pandas4Warning)
except ImportError:
    pass

from pathlib import Path
import pandas as pd
import os


try:
    from gammath_spot import gammath_utils as gut
    from gammath_spot import gammath_data_standardizer as gds
except:
    import gammath_utils as gut
    import gammath_data_standardizer as gds

def get_ticker_summary(tsymbol, provider, path):

    #Get stock info summary from the internet

    if (len(tsymbol) == 0):
        raise ValueError('Invalid symbol')

    #Check if file exists and is it from another day
    file_exists = (path / f'{tsymbol}_summary.csv').exists()

    if file_exists:
        fstat = os.stat(path / f'{tsymbol}_summary.csv')
        dont_need_fetch = gut.check_if_same_day(fstat)
    else:
        dont_need_fetch = False

    #Check if we need to get new summary info
    if (dont_need_fetch):
        return
    else:
        try:
            stock_summary = provider.get_summary(tsymbol)
        except:
            raise ValueError('Stock summary not found')

    #Extract the items of interest in a source-independent format
    #(missing numeric items are saved as 0 and missing state/country as empty string)
    try:
        df = gds.normalize_summary(stock_summary, tsymbol)
    except:
        raise ValueError('Stock summary not found')

    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)

    #Save the history for reference and processing
    df.to_csv(path / f'{tsymbol}_summary.csv')

    return
