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

#Normalizes and validates data returned by a data provider (see gammath_data_provider) before
#it is saved, so that the scraped files have the same format irrespective of the data source.
#Every function raises ValueError if the provider's data cannot be brought into the expected format.

import re
import pandas as pd

try:
    from gammath_spot import gammath_market_time as gmt
except:
    import gammath_market_time as gmt

HISTORY_REQUIRED_COLUMNS = ['Open', 'High', 'Low', 'Close', 'Volume']
HISTORY_ACTION_COLUMNS = ['Dividends', 'Stock Splits']

#Summary fields and their defaults when not provided
SUMMARY_FIELDS = {
    'trailingPE': 0,
    'forwardPE': 0,
    'shortRatio': 0,
    'pegRatio': 0,
    'currentRatio': 0,
    'quickRatio': 0,
    'beta': 0,
    'heldPercentInstitutions': 0,
    'heldPercentInsiders': 0,
    'priceToBook': 0,
    'state': '',
    'country': '',
}

OPTION_CHAIN_REQUIRED_COLUMNS = ['strike', 'openInterest']

SP500_LIST_REQUIRED_COLUMNS = ['Symbol', 'GICS Sector']
SP500_LIST_MIN_LEN = 450

_EXPIRY_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}$')

def normalize_history(df, name=''):
    """
    Daily price history: DatetimeIndex named Date (tz-aware; naive dates are localized to market time),
    sorted, no duplicate dates, columns Open, High, Low, Close, Volume, Dividends, Stock Splits followed by any extra columns.
    """
    if not isinstance(df, pd.DataFrame):
        raise ValueError(f'{name}: history must be a DataFrame')

    missing = [col for col in HISTORY_REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(f'{name}: history missing columns {missing}')

    if not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError(f'{name}: history must be indexed by dates')

    df = df.copy()
    if df.index.tz is None:
        #Date-only history from providers is in market time
        df.index = df.index.tz_localize(gmt.get_market_tz_name())
    df.index.name = 'Date'

    for col in HISTORY_ACTION_COLUMNS:
        if col not in df.columns:
            df[col] = 0.0

    ordered_columns = HISTORY_REQUIRED_COLUMNS + HISTORY_ACTION_COLUMNS
    df = df[ordered_columns + [col for col in df.columns if col not in ordered_columns]]

    df = df[~df.index.duplicated(keep='last')].sort_index()

    return df

def normalize_summary(summary, name=''):
    """
    Single-row DataFrame with exactly the SUMMARY_FIELDS columns (in that order).
    """
    if not isinstance(summary, dict):
        raise ValueError(f'{name}: summary must be a dict')

    values = {field: summary.get(field, default) for field, default in SUMMARY_FIELDS.items()}

    return pd.DataFrame(values, index=range(1))

def normalize_option_expiries(expiries, name=''):
    """
    Series of 'YYYY-MM-DD' strings.
    """
    expiries = [str(expiry) for expiry in expiries]
    bad = [expiry for expiry in expiries if not _EXPIRY_PATTERN.match(expiry)]
    if bad:
        raise ValueError(f'{name}: option expiries must be YYYY-MM-DD strings (got {bad[:3]})')

    return pd.Series(expiries, dtype=object)

def normalize_option_chain(df, name=''):
    """
    Option chain (calls or puts) sorted by strike.
    """
    if not isinstance(df, pd.DataFrame):
        raise ValueError(f'{name}: option chain must be a DataFrame')

    missing = [col for col in OPTION_CHAIN_REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(f'{name}: option chain missing columns {missing}')

    return df.sort_values('strike')

def validate_sp500_list(df):
    """
    S&P500 constituents with at least Symbol and GICS Sector columns.
    """
    if (not isinstance(df, pd.DataFrame)) or not (set(SP500_LIST_REQUIRED_COLUMNS) <= set(df.columns)) or (len(df) < SP500_LIST_MIN_LEN):
        columns = list(df.columns) if isinstance(df, pd.DataFrame) else None
        rows = len(df) if isinstance(df, pd.DataFrame) else None
        raise ValueError(f'Unexpected S&P500 list format (columns: {columns}, rows: {rows})')

    return df

