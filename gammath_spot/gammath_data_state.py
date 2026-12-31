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

#Price history change detection and per-ticker data state (related to stock splits and dividend) shared between pipeline tools.
#
#The scraper gets full price history every time and compares it with the saved history:
#  - No change (within data noise): new days are appended to the saved history.
#  - Uniform change of all saved prices due to a split/dividend since the last run: saved history is replaced.
#    Stock history based gScores don't depend on the price scale, so the historian only needs to
#    rescale the price fields (Close, TPC5Y) of saved micro-gScores.
#  - Any other change (data revisions, adjustment method or data provider change): saved history is replaced
#    and the historian needs to recompute entire micro-gScores history.
#
#The scraper records changes in tickers/<symbol>/<symbol>_data_state.json and the historian uses it:
#  history_epoch: incremented by the scraper whenever the saved history is replaced
#  rebuild_epoch: history_epoch of the last change that needs micro-gScores to be recomputed
#  gscores_epoch: history_epoch that saved micro-gScores are consistent with (updated by the historian)
#  gscores_version: GSCORES_VERSION of the computation of saved micro-gScores (updated by the historian)
#  provider: name of the data provider of the saved history
#  fg_market: broad fear gauge market of the stock (set by the scraper; see gammath_utils)
#  gscores_fg_market: fear gauge market that saved micro-gScores are computed with (updated by the historian)
#  gscores_fg_epoch: fear gauge epoch (see below) that saved micro-gScores are computed with (updated by the historian)
#  last_change: details of the last change (for reference)
#
#Broad fear gauges (tickers/<market>_fear_gauge.csv) are also used by stock history based gScores (CECS), so the scraper
#compares each newly fetched fear gauge with the saved one in the same way (new days are appended if there is no change)
#and records changes in tickers/fear_gauge_state.json: {market: {epoch, provider, last_change}}. epoch is incremented
#whenever the saved fear gauge is replaced and the historian recomputes entire micro-gScores history of stocks whose
#micro-gScores were computed with an earlier epoch of their market's fear gauge.

import json
import os
import threading
import numpy as np
import pandas as pd

try:
    from gammath_spot import gammath_data_provider as gdp
except:
    import gammath_data_provider as gdp

#Fear gauge market used before the fear gauge became market specific (and when none is recorded)
DEFAULT_FG_MARKET = gdp.DEFAULT_FG_MARKET

#Version of stock history based gScores computation. Increment it when a change in the computation makes
#saved micro-gScores inconsistent so that the historian recomputes entire micro-gScores history.
#  1: initial version
#  2: CECS uses S&P500 fear gauge as of each date (instead of the latest fear gauge for all dates)
#  3: MFI of each day uses money flows of last 14 days up to that day (instead of 13 days and the next day)
#     and MFI is undefined (instead of 0) before that and neutral (instead of 100) if there are no money flows
#  4: Corrected indicators: RSI (first averages, flat or only rising prices), Bollinger bands (population standard deviation),
#     MACD (full EMA periods, no rounding of differences), MFI (days with equal typical price),
#     Price (exact 50/200-day and 52-week ranges, streaks ended by a flat day) and
#     LSR (line through the last price no longer depends on rounding noise)
#  5: RSI and MFI are computed from the first day of saved history (instead of restarting at the first day of each 5Y window)
#  6: MACD and slow stochastic are also computed from the first day of saved history
#  7: Kalman filter is also computed from the first day of saved history and Probability (logistic regression) is added
GSCORES_VERSION = 7

#Max relative difference treated as noise between two fetches of the same data
#(Yahoo Finance re-computed adjusted prices differ by up to ~2e-6; smallest dividend adjustments are ~5e-5)
PRICE_TOLERANCE = 1e-5
#Volume tolerance allows for rounding of split-adjusted volumes
VOLUME_TOLERANCE = 1e-3

CHANGE_NONE = 'none'
CHANGE_RESCALE = 'rescale'
CHANGE_REBUILD = 'rebuild'

_PRICE_COLUMNS = ['Open', 'High', 'Low', 'Close']

def _state_file(path, tsymbol):
    return path / f'{tsymbol}_data_state.json'

def read_state(path, tsymbol):
    """
    Returns data state dict for the ticker. Defaults (epochs 0, unknown provider) if there is no state file.
    """
    state = {'provider': None, 'history_epoch': 0, 'rebuild_epoch': 0, 'gscores_epoch': 0, 'gscores_version': None, 'last_change': None}
    try:
        with open(_state_file(path, tsymbol)) as f:
            state.update(json.load(f))
    except FileNotFoundError:
        pass
    return state

def _save_file(file, write):
    #Write to a temporary file and then replace so that the file is never partially written.
    #Each process and thread has its own temporary file: two runs may be working on the same tickers
    tmp_file = file.with_name(f'{file.name}.{os.getpid()}-{threading.get_ident()}.tmp')
    try:
        with open(tmp_file, 'w', newline='') as f:
            write(f)
        os.replace(tmp_file, file)
    finally:
        #Still there only if something failed
        tmp_file.unlink(missing_ok=True)

def _write_json(file, data):
    _save_file(file, lambda f: json.dump(data, f, indent=2))

def save_csv(df, file, **options):
    #For files that another run may be reading at the same time
    _save_file(file, lambda f: df.to_csv(f, **options))

def write_state(path, tsymbol, state):
    _write_json(_state_file(path, tsymbol), state)

def _dates(index):
    #Date part of saved ('YYYY-MM-DD HH:MM:SS-05:00' strings) or fetched (DatetimeIndex) history index
    if isinstance(index, pd.DatetimeIndex):
        return index.strftime('%Y-%m-%d')
    return pd.Index([str(d).split(' ')[0] for d in index])

def classify_history_change(df_saved, df_new):
    """
    Compares saved history with newly fetched full history (both in standardized format).
    Returns (change, info): change is CHANGE_NONE, CHANGE_RESCALE or CHANGE_REBUILD and info is a dict with details.
    The last saved day is not compared as it could have been saved before the market close.
    """
    saved = df_saved.iloc[:-1].copy()
    new = df_new.copy()
    saved.index = _dates(saved.index)
    new.index = _dates(new.index)

    if (len(saved) == 0):
        return CHANGE_REBUILD, {'reason': 'no saved history to compare'}

    missing = saved.index[~saved.index.isin(new.index)]
    if (len(missing)):
        return CHANGE_REBUILD, {'reason': f'{len(missing)} saved dates not in new history (e.g. {missing[0]})'}

    joined = saved[_PRICE_COLUMNS + ['Volume']].join(new[_PRICE_COLUMNS + ['Volume']], rsuffix='_new')

    #Price ratios (new/saved) for rows with valid prices
    saved_prices = joined[_PRICE_COLUMNS].astype(float)
    new_prices = joined[[f'{col}_new' for col in _PRICE_COLUMNS]].astype(float).values
    valid = (saved_prices > 0).all(axis=1).values
    if (not valid.any()):
        return CHANGE_REBUILD, {'reason': 'no valid saved prices to compare'}

    price_ratios = new_prices[valid] / saved_prices.values[valid]
    factor = float(np.median(price_ratios[:, 3]))
    price_dev = float(np.max(np.abs(price_ratios / factor - 1)))

    saved_volumes = joined['Volume'].astype(float).values
    new_volumes = joined['Volume_new'].astype(float).values
    valid_volumes = saved_volumes > 0
    if (valid_volumes.any()):
        volume_ratios = new_volumes[valid_volumes] / saved_volumes[valid_volumes]
        volume_factor = float(np.median(volume_ratios))
        volume_dev = float(np.max(np.abs(volume_ratios / volume_factor - 1))) if volume_factor else np.inf
    else:
        volume_factor = 1.0
        volume_dev = 0.0

    info = {'price_factor': factor, 'volume_factor': volume_factor, 'max_price_deviation': price_dev, 'max_volume_deviation': volume_dev}

    if ((price_dev > PRICE_TOLERANCE) or (volume_dev > VOLUME_TOLERANCE)):
        info['reason'] = 'non-uniform change of saved history'
        return CHANGE_REBUILD, info

    if ((abs(factor - 1) <= PRICE_TOLERANCE) and (abs(volume_factor - 1) <= VOLUME_TOLERANCE)):
        return CHANGE_NONE, info

    #Uniform change; it is expected only from a split/dividend after the saved history
    last_saved_date = _dates(df_saved.index)[-1]
    later = new[new.index >= last_saved_date]
    events = later[(later.get('Dividends', 0) > 0) | (later.get('Stock Splits', 0) > 0)]
    if (len(events) == 0):
        info['reason'] = 'uniform change of saved history without split/dividend'
        return CHANGE_REBUILD, info

    info['reason'] = 'split/dividend: ' + ', '.join(f"{d} dividend {row['Dividends']:g} split {row['Stock Splits']:g}" for d, row in events.iterrows())
    return CHANGE_RESCALE, info

def record_history_change(state, change, info, provider_name, date):
    """
    Updates the data state for a history change detected by the scraper.
    """
    if (change != CHANGE_NONE):
        state['history_epoch'] += 1
        if (change == CHANGE_REBUILD):
            state['rebuild_epoch'] = state['history_epoch']
        state['last_change'] = {'type': change, 'date': date, 'epoch': state['history_epoch'], **info}
    state['provider'] = provider_name
    return state

def get_fg_market(state):
    #Fear gauge market of the stock (S&P500 if not recorded)
    return state.get('fg_market') or DEFAULT_FG_MARKET

def get_gscores_fg_market(state):
    #Fear gauge market of saved micro-gScores (S&P500 for micro-gScores computed before it was recorded)
    return state.get('gscores_fg_market') or DEFAULT_FG_MARKET

def gscores_action(state, fg_epoch=0):
    """
    What the historian needs to do with saved micro-gScores: CHANGE_NONE, CHANGE_RESCALE or CHANGE_REBUILD.
    fg_epoch: current epoch of the stock's fear gauge market (see get_fg_epoch()).
    """
    if ((state['gscores_version'] != GSCORES_VERSION) or (state['gscores_epoch'] < state['rebuild_epoch'])):
        return CHANGE_REBUILD
    if (get_gscores_fg_market(state) != get_fg_market(state)):
        #CECS of saved micro-gScores is based on a different fear gauge
        return CHANGE_REBUILD
    if (state.get('gscores_fg_epoch', 0) < fg_epoch):
        #CECS of saved micro-gScores is based on fear gauge data that has since changed
        return CHANGE_REBUILD
    if (state['gscores_epoch'] < state['history_epoch']):
        return CHANGE_RESCALE
    return CHANGE_NONE

def rescale_gscores(df_gscores, df_history):
    """
    Rescales price fields of saved micro-gScores to the current (re-adjusted) history.
    Raises ValueError if any micro-gScores date is not in the history.
    """
    closes = pd.Series(df_history['Close'].astype(float).values, index=_dates(df_history['Date']))
    closes = closes[~closes.index.duplicated(keep='last')]

    missing = ~df_gscores['Date'].isin(closes.index)
    if missing.any():
        raise ValueError(f"micro-gScores date {df_gscores['Date'][missing].iloc[0]} not in history")

    new_closes = closes[df_gscores['Date']].values
    old_closes = df_gscores['Close'].astype(float).values
    factors = np.where(old_closes > 0, new_closes / np.where(old_closes > 0, old_closes, 1), 1.0)

    df_gscores = df_gscores.copy()
    df_gscores['Close'] = np.round(new_closes, 3)
    df_gscores['TPC5Y'] = df_gscores['TPC5Y'].astype(float) * factors
    return df_gscores

#Broad fear gauge data state (see module comments)
FG_STATE_FILE = 'fear_gauge_state.json'

def read_fg_state(tickers_path):
    """
    Returns fear gauge state dict {market: {epoch, provider, last_change}} ({} if there is no state file).
    """
    try:
        with open(tickers_path / FG_STATE_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}

def write_fg_state(tickers_path, fg_state):
    _write_json(tickers_path / FG_STATE_FILE, fg_state)

def get_fg_epoch(fg_state, market):
    """
    Current epoch of the market's fear gauge (0 if not recorded).
    """
    return fg_state.get(market, {}).get('epoch', 0)

def classify_fg_change(df_saved, df_new):
    """
    Compares saved fear gauge with newly fetched full fear gauge history (both in standardized history format).

    Returns (changed, info). Any change of saved days (values, missing days or days added before the last saved day)
    changes fear gauge based gScores of those days. The last saved day is not compared as it could have been saved
    before the market close.
    """
    saved = df_saved['Close'].iloc[:-1].astype(float)
    new = df_new['Close'].astype(float)
    saved.index = _dates(saved.index)
    new.index = _dates(new.index)

    if (len(saved) == 0):
        return True, {'reason': 'no saved fear gauge to compare'}

    missing = saved.index[~saved.index.isin(new.index)]
    if (len(missing)):
        return True, {'reason': f'{len(missing)} saved dates not in new fear gauge (e.g. {missing[0]})'}

    last_saved_date = _dates(df_saved.index)[-1]
    added = new.index[(new.index < last_saved_date) & ~new.index.isin(saved.index)]
    if (len(added)):
        return True, {'reason': f'{len(added)} dates added before the last saved date (e.g. {added[0]})'}

    new_values = new[saved.index].values
    saved_values = saved.values
    dev = np.abs(new_values - saved_values) / np.maximum(np.abs(saved_values), 1e-12)
    dev = np.where(np.isnan(new_values) & np.isnan(saved_values), 0.0, dev)
    max_dev = float(np.nanmax(dev)) if np.isfinite(dev).any() else 0.0
    if (np.isnan(dev).any() or (max_dev > PRICE_TOLERANCE)):
        changed_dates = saved.index[~(dev <= PRICE_TOLERANCE)]
        return True, {'reason': f'{len(changed_dates)} saved values changed (e.g. {changed_dates[0]})', 'max_deviation': max_dev}

    return False, {'max_deviation': max_dev}
