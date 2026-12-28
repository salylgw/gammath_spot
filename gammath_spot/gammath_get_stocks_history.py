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

import pandas as pd
import shutil
from pathlib import Path

try:
    from gammath_spot import gammath_utils as gut
    from gammath_spot import gammath_data_standardizer as gds
    from gammath_spot import gammath_data_provider as gdp
    from gammath_spot import gammath_data_state as gdst
except:
    import gammath_utils as gut
    import gammath_data_standardizer as gds
    import gammath_data_provider as gdp
    import gammath_data_state as gdst
try:
    from gammath_spot import gammath_market_time as gmt
except:
    import gammath_market_time as gmt


def fetch_history(tsymbol, provider, index_name):
    #Get full history from the provider and bring it into the source-independent format
    if (index_name is None):
        history = provider.get_history(tsymbol)
    else:
        history = provider.get_index_history(index_name)

    return gds.normalize_history(history, tsymbol)

def get_ticker_history(tsymbol, provider, path, index_name=None):
    #index_name: one of gammath_data_provider.INDEX_* to get index history (saved as tsymbol) instead of stock history
    #
    #Full history is obtained every time and compared with the saved history (see gammath_data_state):
    #  - No change: new days are appended to the saved history (saved days are kept as is)
    #  - Split/dividend or any other change of saved prices: saved history is replaced and the change is
    #    recorded in <tsymbol>_data_state.json for the historian

    if (len(tsymbol) == 0):
        raise ValueError('Invalid symbol')

    mtdpy, mtd5y = gut.get_min_trading_days()

    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)

    history_file = path / f'{tsymbol}_history.csv'

    #Obtain full stock history
    try:
        stock_history = fetch_history(tsymbol, provider, index_name)
    except:
        raise RuntimeError('Error obtaining stock history')

    #Remove rows with nan values (if any)
    stock_history = stock_history.dropna(how='any')

    if (len(stock_history) < mtd5y):
        raise ValueError('Insufficient length for stock history')

    state = gdst.read_state(path, tsymbol)

    if (history_file.exists()):
        try:
            #Exact float parsing so that saved days are written back unchanged
            df_saved = pd.read_csv(history_file, index_col='Date', float_precision='round_trip')
        except:
            df_saved = None

        if (df_saved is None) or (len(df_saved) == 0):
            change, info = gdst.CHANGE_REBUILD, {'reason': 'saved history unreadable'}
        elif ((state['provider'] is not None) and (state['provider'] != provider.get_name())):
            change, info = gdst.CHANGE_REBUILD, {'reason': f"data provider changed from {state['provider']} to {provider.get_name()}"}
        else:
            change, info = gdst.classify_history_change(df_saved, stock_history)

        if (change == gdst.CHANGE_NONE):
            #Keep saved days as is; replace the last saved day (could have been saved before the market close) and add new days
            last_saved_date = df_saved.index[len(df_saved)-1].split(' ')[0]
            new_days = stock_history[stock_history.index.strftime('%Y-%m-%d') >= last_saved_date]
            stock_history = pd.concat([df_saved.iloc[:-1], new_days])
        else:
            print(f'\n{tsymbol}: price history changed ({change}): {info.get("reason", "")}')

        #Always save the previous price history for reference
        shutil.copyfile(history_file, path / f'{tsymbol}_history_prev.csv')
    else:
        #No saved history to keep micro-gScores (if any) consistent with
        change, info = gdst.CHANGE_REBUILD, {'reason': 'no saved history'}

    try:
        #Save the history file without nan-rows for processing
        gdst.save_csv(stock_history, history_file)
    except:
        raise RuntimeError('Stock history file RW error')

    #Record the change for the historian (after the history is saved)
    state = gdst.record_history_change(state, change, info, provider.get_name(), gmt.market_today_str())
    if (index_name is None):
        #Fear gauge market of the stock for the analysis and historian
        state['fg_market'] = gut.resolve_fg_market(provider, tsymbol)
    gdst.write_state(path, tsymbol, state)

    return

def get_sp500_history(path, provider=None):
    if provider is None:
        provider = gdp.get_default_provider()

    get_ticker_history('SP500', provider, path, index_name=gdp.INDEX_SP500)
    return
