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

import sys
import os
import multiprocessing as mp
from multiprocessing.connection import wait
import time
from pathlib import Path
import warnings

#Numerical libraries (numpy/BLAS/numexpr etc.) may spawn multiple threads per process.
#We already run one process per usable CPU so limit each process to one thread to avoid
#oversubscribing CPUs and to have predictable multicore use.
#These must be in the environment before a process imports numpy, so this is done before the
#imports below (and modules that import numpy or pandas must import gammath_utils first). Child processes are spawned
#so they inherit the parent's environment at the time they are started.
SINGLE_THREAD_ENV_VARS = ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'VECLIB_MAXIMUM_THREADS', 'NUMEXPR_NUM_THREADS')

def limit_threads_per_process():
    for var in SINGLE_THREAD_ENV_VARS:
        #Only write when needed. Modifying the environment isn't thread-safe and this
        #may be called from tool threads (GUI) after the first call made at import time
        if (os.environ.get(var) != '1'):
            os.environ[var] = '1'

limit_threads_per_process()

#Pandas4Warning only exists in pandas 3.x (Python 3.11+); skip the filter on older pandas
try:
    from pandas.errors import Pandas4Warning
    warnings.filterwarnings('ignore', category=Pandas4Warning)
except ImportError:
    pass

import pandas as pd
import re
import numpy as np
from glob import glob

try:
    from gammath_spot import version
    from gammath_spot import gammath_get_stocks_history as gsh
    from gammath_spot import gammath_data_provider as gdp
    from gammath_spot import gammath_data_standardizer as gds
    from gammath_spot import gammath_market_time as gmt
    from gammath_spot import gammath_data_state as gdst
except:
    import version
    import gammath_get_stocks_history as gsh
    import gammath_data_provider as gdp
    import gammath_data_standardizer as gds
    import gammath_market_time as gmt
    import gammath_data_state as gdst


#Number of trading days varies across the globe.
#Some stock exchanges are closed more than US stocks exchanges.
#As a result, setting the minimum to 239 to accomodate stock exchanges
#in multiple geographical areas
MIN_TRADING_DAYS_PER_YEAR = 239
MIN_TRADING_DAYS_FOR_5_YEARS = (MIN_TRADING_DAYS_PER_YEAR*5)

def get_gammath_spot_version_string():
    #Show version for GUI
    return f'version {version.__version__}'

def set_child_process_start_method():

    try:
        start_method = mp.get_start_method(allow_none=True)
    except:
        start_method = None

    #set_start_method should be called only once preferrably from main function
    if (start_method != 'spawn'):
        try:
            mp.set_start_method('spawn')
        except RuntimeError:
            print(f'WARNING: Could not switch start method to spawn; Start method is {start_method}')

def get_usable_cpu_count():

    #Check how many cores we have to be able to run in parallel
    #Need to check portability on this.
    #os.name can be used to check posix
    #os.name 'nt' could be used for windows as os.uname won't be supported on Windows
    #If os.name is 'posix' then os.uname().sysname could be used to check which OS
    try:
        cores_to_use = len(os.sched_getaffinity(0))
    except:
        #Workaround. Need to find a better way at some point
        cores_to_use = ((mp.cpu_count())//2)

    #Might need to change the way number of usable cores is obtained in certain environments

    if (cores_to_use < 1):
        cores_to_use = 1

    return cores_to_use

def read_watchlist_symbols(sf_name):
    """
    Read the watchlist and return (rows_count, symbols).
    rows_count: Number of rows in the watchlist (same count the GUI uses for its progress bar).
    symbols: Unique and non-blank ticker symbols in watchlist order.
    Raises an exception if the watchlist can't be read or has no valid ticker symbols.
    """

    #Read all values as text and don't convert anything to NaN.
    #This preserves symbols such as 'NA'/'NAN' and numeric symbols (e.g. '0700') exactly as written
    watch_list = pd.read_csv(sf_name, dtype=str, keep_default_na=False)

    if ('Symbol' not in watch_list.columns):
        raise ValueError("Missing 'Symbol' column")

    rows_count = len(watch_list)

    symbols = []
    seen = set()
    for sym in watch_list['Symbol']:
        #Short rows can still produce NaN (non-str) values
        if (not isinstance(sym, str)):
            continue

        sym = sym.strip()

        #Drop blanks and duplicates (same ticker in 2 processes would write the same files concurrently)
        if (sym and (sym not in seen)):
            seen.add(sym)
            symbols.append(sym)

    if (not symbols):
        raise ValueError('No valid ticker symbols')

    skipped = rows_count - len(symbols)
    if (skipped):
        print(f'WARNING: Skipping {skipped} blank/duplicate watchlist entries')

    return rows_count, symbols

def _run_job_in_child(name, target, args):
    #Entry point of each child process. Report errors as text and a non-zero exit code
    #so nothing needs to be pickled back to the parent
    try:
        target(*args)
    except Exception as e:
        print(f'ERROR: Failed to process {name}: {type(e).__name__}: {e}', flush=True)
        sys.exit(1)

def stop_processes(procs, grace_period=10.0):
    #Terminate all first so they shut down concurrently
    for proc in procs:
        try:
            if proc.is_alive():
                proc.terminate()
        except ValueError:
            #Already closed
            pass

    deadline = time.monotonic() + grace_period
    for proc in procs:
        try:
            proc.join(timeout=max(0.0, (deadline - time.monotonic())))

            #Force kill if it didn't exit within grace period
            if proc.is_alive():
                proc.kill()
                proc.join()

            #Release handles and resources
            proc.close()
        except ValueError:
            #Already closed
            pass

def run_jobs_in_parallel(jobs, timeout=None, on_progress=None, max_parallel=None):
    """
    Run each job in its own child process with up to max_parallel (default: usable CPUs) processes at a time.
    The next job starts as soon as any running process exits (instead of waiting for a whole batch).
    Waiting on process sentinels (rather than using a Pool) means a crashed child can't hang the run.

    jobs: List of (name, target, args). target must be picklable (module level function or a bound method of a picklable instance).
    timeout: Max seconds a single job may run before it's terminated (None: no limit).
    on_progress: Called with the number of finished jobs (success or failure) whenever that number changes.

    Returns the list of names of jobs that failed (non-zero exit, crashed, timed out or failed to start).
    """

    #Child processes inherit environment so this needs to be in place before starting them
    limit_threads_per_process()

    #Set the start method for launching parallel processes
    #Python 3.8 onwards 'spawn' is the default method for MacOS and is supported on Linux and Windows
    #so using it for portability. Spawn method is much slower compared to 'fork' method. If there are no unsafe changes made to this project then on MacOS and Linux this can be changed to use 'fork'
    set_child_process_start_method()

    if (max_parallel is None):
        max_parallel = get_usable_cpu_count()
    max_parallel = max(1, int(max_parallel))

    if ((timeout is not None) and (timeout <= 0)):
        raise ValueError(f'Invalid timeout: {timeout}')

    #Reverse so that pop() returns jobs in the given order
    pending_jobs = list(reversed(jobs))
    active_procs = {}
    failed = []
    finished_count = 0
    reported_count = 0

    try:
        while (pending_jobs or active_procs):
            while (pending_jobs and (len(active_procs) < max_parallel)):
                name, target, args = pending_jobs.pop()
                proc = mp.Process(target=_run_job_in_child, args=(name, target, tuple(args),))
                try:
                    proc.start()
                except Exception as e:
                    #e.g. Out of resources or non-picklable args. Count it as failed and keep going
                    print(f'ERROR: Failed to start process for {name}: {type(e).__name__}: {e}', flush=True)
                    failed.append(name)
                    finished_count += 1
                    continue

                active_procs[proc.sentinel] = (proc, name, time.monotonic())

            if (active_procs):
                #Wakeup if any process exits or when the oldest one times out
                if (timeout is None):
                    wait_timeout = None
                else:
                    oldest_start = min(start for _, _, start in active_procs.values())
                    wait_timeout = max(0.0, (timeout - (time.monotonic() - oldest_start)))

                #Finished processes
                for sentinel in wait(list(active_procs), timeout=wait_timeout):
                    proc, name, _ = active_procs.pop(sentinel)
                    proc.join()
                    if (proc.exitcode != 0):
                        print(f'ERROR: {name} process exited with code {proc.exitcode}', flush=True)
                        failed.append(name)

                    #Running out of resources so need to close handles and release resources
                    proc.close()
                    finished_count += 1

                #Kill hung processes (if any) that exceeded timeout
                if (timeout is not None):
                    curr_time = time.monotonic()
                    expired = [s for s, (_, _, start) in active_procs.items() if ((curr_time - start) >= timeout)]
                    if (expired):
                        procs_to_stop = []
                        for sentinel in expired:
                            proc, name, _ = active_procs.pop(sentinel)
                            print(f'ERROR: {name} timed out after {timeout}s. Terminating', flush=True)
                            procs_to_stop.append(proc)
                            failed.append(name)
                            finished_count += 1
                        stop_processes(procs_to_stop)

            #Report progress (only when it changes)
            if ((on_progress is not None) and (finished_count != reported_count)):
                reported_count = finished_count
                on_progress(finished_count)

    finally:
        #Don't leave orphaned children behind if we bail out early (exception or KeyboardInterrupt)
        if (active_procs):
            print(f'WARNING: Stopping {len(active_procs)} running processes', flush=True)
            stop_processes([proc for proc, _, _ in active_procs.values()])
            active_procs.clear()

    return failed

def run_tickers_in_parallel(symbols, rows_count, target, extra_args=(), info_queue=None, tool='', timeout=None, final_row_ends_progress=False):
    """
    Run target(symbol, *extra_args) for each symbol, each in its own child process (see run_jobs_in_parallel).
    Progress bar (if any) is updated with the number of processed watchlist rows. Skipped (blank/duplicate) rows
    count as processed so the count matches the GUI's watchlist length.

    The GUI stops tracking a tool's progress on receiving 0 or its progress bar maximum and nothing reads the queue
    after that (any further message would block forever). So this never reports 0 and the caller must send the final
    progress update. final_row_ends_progress: True if the GUI progress bar maximum is rows_count (e.g. Historian)
    so the caller is the only one to report it. Otherwise this can report up to rows_count.

    Returns the list of symbols that failed.
    """

    skipped_count = rows_count - len(symbols)
    if (skipped_count < 0):
        raise ValueError(f'rows_count ({rows_count}) is less than number of symbols ({len(symbols)})')

    max_report = (rows_count - 1) if final_row_ends_progress else rows_count

    def on_progress(finished_count):
        rows_done = skipped_count + finished_count
        if (0 < rows_done <= max_report):
            send_msg_to_gui_if_thread(info_queue, tool, rows_done)

    jobs = [(sym, target, ((sym,) + tuple(extra_args))) for sym in symbols]

    failed = run_jobs_in_parallel(jobs, timeout=timeout, on_progress=(on_progress if (info_queue is not None) else None))

    if (failed):
        print(f'\nERROR: {len(failed)} of {len(symbols)} tickers failed: {", ".join(failed)}\n')

    return failed

def get_min_trading_days():
    return MIN_TRADING_DAYS_PER_YEAR, MIN_TRADING_DAYS_FOR_5_YEARS


def get_sh_gscores_df_columns():
    sh_gscores_columns = ('Date', 'Close', 'Price', 'RSI', 'BBANDS', 'MACD', 'KF', 'OLS', 'MFI', 'Stoch', 'SH_gScore', 'CECS', 'TPC5Y', 'LSR', 'Probability')

    return sh_gscores_columns

def get_sci_gscores_df_columns():
    sci_gscores_columns = ('Options', 'PE', 'PEG', 'Beta', 'PBR', 'QBS', 'IHP', 'INSHP', 'FAST', 'SCI_gScore')

    return sci_gscores_columns

def get_trading_bt_columns():
    trading_bt_columns = ('Date', 'Price', 'Action', 'Quantity', 'Avg_Price', 'Profit', 'Return_Pct', 'SP500_Pct', 'Days_Held', 'Last_Price', 'Stage', 'Notes')
    return trading_bt_columns

def get_tool_msg_struct():
    tool_msg_struct = {'Tool': 'None', 'PD': 0}

    return tool_msg_struct

def get_tickers_dir():
    tickers_dir = Path('tickers')
    return tickers_dir

def get_gscores_screening_df_columns():
    gscores_screening_columns = ('Options', 'FAST')

    return gscores_screening_columns

def get_gscores_results_df_columns():
    gscores_results_columns = ('Ticker', 'sh_gscore', 'sci_gscore', 'Note')

    return gscores_results_columns

#DISABLED (unused): to use it again, remove one leading # from each line of this block
#def get_news_scraper_df_columns():
#    news_scraper_df_columns = ('title', 'date', 'link', 'nhss')
#
#    return news_scraper_df_columns

def check_if_same_day(fstat):

    #Compare full date (not just day of month) of last modification with today (both in market time)
    return (gmt.market_date_from_timestamp(fstat.st_mtime) == gmt.market_today())

#End index (position in prices) of each n days interval used by get_price_sigmoid (oldest first)
def get_price_sigmoid_end_indices(prices_len, n_days_interval):

    if (n_days_interval <= 0):
        raise ValueError('Invalid interval')

    #Consecutive non-overlapping intervals that end at the last price; leading prices that don't fill an interval are unused
    return np.arange(prices_len-1, n_days_interval-1, -n_days_interval)[::-1]

#Common function to generate price sigmoid
#Specify 'n' days interval for checking the diff
def get_price_sigmoid(prices, n_days_interval):

    #One value per interval (see get_price_sigmoid_end_indices): 1 if price at the end >= price at the start else 0
    prices_na = np.asarray(prices, dtype=float).ravel()
    ends = get_price_sigmoid_end_indices(len(prices_na), n_days_interval)

    prices_sigmoid = pd.Series((prices_na[ends-n_days_interval] <= prices_na[ends]).astype(int))

    return (prices_sigmoid)

#Could use memoization or cache if used frequently; Not expected to go beyond index 20
def get_nth_fib(index):
    if index <= 1:
       return index

    prev, curr = 0, 1
    for _ in range(2, index+1):
        prev, curr = curr, prev + curr

    return curr

def send_msg_to_gui_if_thread(info_queue, tool, data):
    if (info_queue != None):
        tool_msg = get_tool_msg_struct()
        tool_msg['Tool'] = tool
        tool_msg['PD'] = data
        info_queue.put(tool_msg)
        info_queue.join()

#Get list for watchlists (name and path) in current working dir
def get_watchlist_list():

    wl_fp_list = []

    #Get all csv file names with path in current working dir
    fp_list = glob(os.getcwd() + '/*.csv')

    #Extract watchlists (name and paths)
    for file in fp_list:
        #Read the file. One that can't be read (e.g. empty) must not stop the others from being listed
        try:
            df = pd.read_csv(file)
        except Exception:
            print(f'Skipped {os.path.basename(file)}: not a readable CSV file')
            continue
        #Check if it has only Symbol column
        if ((len(df.columns) == 1) and (df.columns[0] == 'Symbol')):
            #Name with full path
            wl_fp_list.append(file)

    return wl_fp_list

def get_curr_ker(observations, lbw=14, state=None, return_state=False):
    #Calculate Kaufman Efficiency Ratio of each day (0 until there are lbw price changes)
    #Pass state (last returned value when return_state=True) along with only the new days to continue
    new_values = np.asarray(observations, dtype=float).ravel()
    values = new_values if (state is None) else np.concatenate((state, new_values))

    KER = np.zeros(len(values))
    num_windows = len(values) - lbw

    if (num_windows > 0):
        #Net change over lookback window
        net_change = np.abs(values[lbw:] - values[:-lbw])

        #Sum of absolute changes for each bar within the window
        #Each window is summed separately (no running sums) so there is no accumulated rounding error
        changes = np.abs(np.diff(values))
        absolute_changes = np.zeros(num_windows)
        for k in range(lbw):
            absolute_changes += changes[k:k+num_windows]

        np.divide(net_change, absolute_changes, out=KER[lbw:], where=absolute_changes != 0)
        KER = np.clip(KER, 0.0, 1.0)

    #Only new days
    KER = KER[len(values)-len(new_values):]

    if return_state:
        #Copy so that the state doesn't keep entire history in memory
        return KER, values[max(len(values) - lbw, 0):].copy()

    return KER

def get_quartiles(values):
    #25/50/75 percentile (same as quantile() of pandas Series but much faster); NaN when there are no values
    #values: numpy array without NaNs (unlike pandas, NaNs are not skipped here so drop them first)
    if (len(values) == 0):
        return np.nan, np.nan, np.nan

    ordered = np.sort(values)
    last = len(ordered) - 1
    quartiles = []
    for q in (0.25, 0.5, 0.75):
        position = q * last
        low = int(position)
        fraction = position - low
        low_val = float(ordered[low])
        high_val = float(ordered[min(low + 1, last)])
        diff = high_val - low_val
        #Interpolate from the nearest side like numpy does
        quartiles.append((low_val + diff * fraction) if (fraction < 0.5) else (high_val - diff * (1 - fraction)))

    return tuple(quartiles)

#Broad (market-wide) fear gauges
#The data provider gives the list of fear gauges ({market: volatility index}; see DataProvider.get_fear_gauges())
#and the fear gauge market of each stock (DataProvider.get_fear_gauge_market()). The scraper saves each fear gauge
#as tickers/<market>_fear_gauge.csv and records each stock's fear gauge market in its data state (fg_market) so that
#the analysis and historian (which don't use the provider) use the fear gauge of the stock's market.
#Stocks of markets without a fear gauge use the S&P500 VIX (DEFAULT_FG_MARKET).
#Each fear gauge is saved only for the trading days of its market (DataProvider.get_fear_gauge_calendar()).
DEFAULT_FG_MARKET = gdp.DEFAULT_FG_MARKET

_FG_MARKET_PATTERN = re.compile(r'^[A-Za-z0-9_-]+$')

def get_fear_gauge_file(market):
    return get_tickers_dir() / f'{market}_fear_gauge.csv'

def resolve_fg_market(provider, tsymbol):
    #Scraper: fear gauge market of the stock from the provider. DEFAULT_FG_MARKET if the provider doesn't know it
    #or the market's fear gauge hasn't been saved (GUTILS.get_fg() is run before getting the stocks data).
    try:
        market = provider.get_fear_gauge_market(tsymbol)
    except Exception as e:
        print(f'ERROR getting fear gauge market for {tsymbol}: {e}')
        market = None

    if ((not market) or (not _FG_MARKET_PATTERN.match(market)) or (not get_fear_gauge_file(market).exists())):
        return DEFAULT_FG_MARKET

    return market

#Stock fear gauge markets cached per process: {data state file path: (file modification time, market)}
_stock_fg_market_cache = {}

def get_stock_fg_market(path, tsymbol):
    #Analysis/historian: fear gauge market recorded by the scraper in the stock's data state
    #(cached as it is called for every date of every stock in history runs)
    state_file = (path / f'{tsymbol}_data_state.json').resolve()
    try:
        mtime = os.stat(state_file).st_mtime
    except FileNotFoundError:
        return DEFAULT_FG_MARKET

    cached = _stock_fg_market_cache.get(state_file)
    if ((cached is None) or (cached[0] != mtime)):
        cached = (mtime, gdst.get_fg_market(gdst.read_state(path, tsymbol)))
        _stock_fg_market_cache[state_file] = cached

    return cached[1]

#Broad fear gauge data cached per process: {file path: (file modification time, dates, closes, gscores memo)}
#gscores memo: {fear gauge history length: gScore} (history based runs score the same dates for every stock)
_broad_fg_cache = {}
#Markets already warned about missing fear gauge data (warn only once per process per market)
_broad_fg_missing_warned = set()

#DISABLED (unused): to use it again, remove one leading # from each line of this block
#def get_broad_fear_gauge(market=DEFAULT_FG_MARKET):
#    #Returns (dates as 'YYYY-MM-DD' strings, closing values) of the market's fear gauge history or (None, None) if not available
#    cached = _get_broad_fg_cached(market)
#    if (cached is None):
#        return None, None
#
#    return cached[1], cached[2]

def _get_broad_fg_cached(market):
    #Returns the cache entry (mtime, dates, closes, gscores memo) of the market's fear gauge or None if not available
    #Same cache key everytime (abspath instead of resolve() as resolve() does a filesystem lookup per path component)
    fg_file = os.path.abspath(get_fear_gauge_file(market))
    try:
        mtime = os.stat(fg_file).st_mtime
    except FileNotFoundError:
        return None

    cached = _broad_fg_cache.get(fg_file)
    if ((cached is None) or (cached[0] != mtime)):
        broad_fg = pd.read_csv(fg_file, usecols=['Date', 'Close']).dropna()

        #Market-local 'YYYY-MM-DD' (dates are saved tz-aware with DST-dependent offsets, so take the date part
        #instead of parsing, which fails on mixed offsets) and enforce ascending order for np.searchsorted
        parsed_dates = broad_fg['Date'].astype(str).str[:10]
        order = np.argsort(parsed_dates.to_numpy(dtype=str), kind='stable')
        dates = parsed_dates.to_numpy(dtype=str)[order]
        closes = broad_fg['Close'].to_numpy(dtype=float)[order]
        cached = (mtime, dates, closes, {})
        _broad_fg_cache[fg_file] = cached

    return cached

def _warn_broad_fg_missing(market, msg):
    #Warn only once per process per market (called for every date of every stock in history runs)
    if (market not in _broad_fg_missing_warned):
        print(f'WARNING: {msg}')
        _broad_fg_missing_warned.add(market)

def _as_of_date_str(as_of_date):
    #'YYYY-MM-DD' (market-local) of as_of_date without pd.to_datetime() in the common cases (called for every date of
    #every stock in history runs). Saved dates are strings like 'YYYY-MM-DD[ HH:MM:SS+HH:MM]' so take the date part
    #(same as for the fear gauge dates); Timestamp/datetime/date are formatted directly.
    if (isinstance(as_of_date, str)):
        if ((len(as_of_date) >= 10) and (as_of_date[4] == '-') and (as_of_date[7] == '-') and
            ((len(as_of_date) == 10) or (as_of_date[10] in ' T'))):
            return as_of_date[:10]
    elif (hasattr(as_of_date, 'strftime')):
        return as_of_date.strftime('%Y-%m-%d')

    #Uncommon format
    return pd.to_datetime(as_of_date).strftime('%Y-%m-%d')

def compute_broad_fg_gscore(as_of_date=None, market=DEFAULT_FG_MARKET):
    #Broad market fear gauge gScore as of the given date ('YYYY-MM-DD'; None for latest available).
    #Uses the fear gauge value on that date (or the latest one before it) relative to fear gauge history up to
    #that date so that history based gScores for past dates aren't based on later fear gauge values.
    #market: fear gauge market (see get_stock_fg_market()); falls back to the S&P500 VIX if its data isn't available.
    cached = _get_broad_fg_cached(market)
    if ((cached is None) and (market != DEFAULT_FG_MARKET)):
        _warn_broad_fg_missing(market, f'{market} fear gauge data not found; using {DEFAULT_FG_MARKET} fear gauge')
        market = DEFAULT_FG_MARKET
        cached = _get_broad_fg_cached(market)

    if (cached is None):
        _warn_broad_fg_missing(market, f'{market} fear gauge data not found; using neutral fear gauge gScore')
        return 0.0

    _, dates, closes, gscores_memo = cached
    if (as_of_date is None):
        fg_len = len(closes)
    else:
        fg_len = int(np.searchsorted(dates, _as_of_date_str(as_of_date), side='right'))

    if (fg_len == 0):
        #No fear gauge data as of that date
        return 0.0

    broad_fg_gscore = gscores_memo.get(fg_len)
    if (broad_fg_gscore is None):
        fg_history = closes[:fg_len]
        bp, mp, tp = get_quartiles(fg_history)
        curr_fg = fg_history[-1]
        if (curr_fg <= bp):
            broad_fg_gscore = 1.0
        elif (curr_fg <= mp):
            broad_fg_gscore = 0.5
        elif (curr_fg >= tp):
            broad_fg_gscore = -1.0
        else:
            broad_fg_gscore = -0.5
        gscores_memo[fg_len] = broad_fg_gscore

    return broad_fg_gscore

class GUTILS:

    def get_fg(self, provider=None):
        if provider is None:
            provider = gdp.get_default_provider()

        path = get_tickers_dir()
        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)

        fetched = {}
        def get_index_data(index_name, purpose='fear gauge'):
            #Fetch each index (volatility index or trading calendar index) once
            if (index_name not in fetched):
                try:
                    index_data = gds.normalize_history(provider.get_index_history(index_name), index_name)
                    if (len(index_data) == 0):
                        raise ValueError('no data')
                except Exception as e:
                    print(f'ERROR getting {index_name} ({purpose}): {e}')
                    index_data = None
                fetched[index_name] = index_data
            return fetched[index_name]

        unaligned = set()
        def align_to_trading_days(fg_data, market):
            #Drop fear gauge values on days the market didn't trade (e.g. volatility indices published on exchange
            #holidays) so that the fear gauge lines up with the market's trading days. Values before the start or after
            #the end of the calendar index history are kept (e.g. calendar index not yet updated for the latest day).
            try:
                calendar_index = provider.get_fear_gauge_calendar(market)
            except Exception as e:
                print(f'ERROR getting {market} trading calendar index: {e}')
                calendar_index = None
            if (not calendar_index):
                return fg_data

            calendar_data = get_index_data(calendar_index, f'{market} trading calendar')
            if (calendar_data is None):
                if (market not in unaligned):
                    print(f'WARNING: {market} fear gauge not aligned to trading days')
                    unaligned.add(market)
                return fg_data

            #Market-local dates of each index
            calendar_dates = calendar_data.index.strftime('%Y-%m-%d')
            fg_dates = fg_data.index.strftime('%Y-%m-%d')
            keep = (fg_dates.isin(calendar_dates) | (fg_dates < calendar_dates.min()) | (fg_dates > calendar_dates.max()))
            return fg_data[keep]

        #Full volatility index history of each market (from the provider) is used as that market's broad fear gauge
        try:
            fear_gauges = dict(provider.get_fear_gauges() or {})
        except Exception as e:
            print(f'ERROR getting list of fear gauges: {e}')
            fear_gauges = {}
        #S&P500 VIX is always used (for stocks of markets without a fear gauge)
        fear_gauges.setdefault(DEFAULT_FG_MARKET, gdp.INDEX_VIX)

        #Changes of saved fear gauges are recorded for the historian (see gammath_data_state)
        fg_state = gdst.read_fg_state(path)
        provider_name = provider.get_name()

        for market, fg_index in fear_gauges.items():
            if (not _FG_MARKET_PATTERN.match(str(market))):
                print(f'ERROR: invalid fear gauge market name {market!r}')
                continue
            fg_data = get_index_data(fg_index)
            if (fg_data is None):
                continue

            fg_data = align_to_trading_days(fg_data, market)
            fg_file = get_fear_gauge_file(market)
            market_state = fg_state.setdefault(market, {'epoch': 0, 'provider': None, 'last_change': None})

            df_saved = None
            if (fg_file.exists()):
                try:
                    #Exact float parsing so that saved days are written back unchanged
                    df_saved = pd.read_csv(fg_file, index_col='Date', float_precision='round_trip')
                except Exception:
                    df_saved = None

            if ((df_saved is None) or (len(df_saved) == 0)):
                changed, info = True, {'reason': 'no saved fear gauge'}
            elif ((market_state['provider'] is not None) and (market_state['provider'] != provider_name)):
                changed, info = True, {'reason': f"data provider changed from {market_state['provider']} to {provider_name}"}
            else:
                changed, info = gdst.classify_fg_change(df_saved, fg_data)

            if (not changed):
                #Keep saved days as is; replace the last saved day (could have been saved before the market close) and add new days
                last_saved_date = str(df_saved.index[len(df_saved)-1]).split(' ')[0]
                new_days = fg_data[fg_data.index.strftime('%Y-%m-%d') >= last_saved_date]
                fg_data = pd.concat([df_saved.iloc[:-1], new_days])
            elif (df_saved is not None):
                print(f'\n{market} fear gauge changed: {info.get("reason", "")}')

            gdst.save_csv(fg_data, fg_file)

            if (changed):
                market_state['epoch'] += 1
                market_state['last_change'] = {'date': gmt.market_today_str(), 'epoch': market_state['epoch'], **info}
            market_state['provider'] = provider_name

        gdst.write_fg_state(path, fg_state)

        #US volatility indices (CBOE VIX, VXD, VXN)
        #Saved in the same format as the earlier FRED files (DATE,<name>) for checking for accuracy
        for fg, fg_index in (('VIXCLS', gdp.INDEX_VIX), ('VXDCLS', gdp.INDEX_VXD), ('VXNCLS', gdp.INDEX_VXN)):
            fg_data = get_index_data(fg_index)
            if (fg_data is None):
                continue

            fg_close = align_to_trading_days(fg_data, DEFAULT_FG_MARKET)['Close'].dropna()
            fg_close.index = fg_close.index.strftime('%Y-%m-%d')
            fg_close.index.name = 'DATE'
            gdst.save_csv(fg_close[fg_close.index >= '2010-01-01'].rename(fg), path / f'{fg}_fear_gauge.csv')

    def get_sp500_list(self, provider=None):
        if provider is None:
            provider = gdp.get_default_provider()

        path = get_tickers_dir() / 'SP500'

        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)

        sp500_list_file = path / 'SP500_list.csv'
        sp500_etag_file = path / 'SP500_list.etag'

        file_exists = False
        try:
            #Get existing file
            file_exists = sp500_list_file.exists()

            #Fetch only once a day
            if file_exists and check_if_same_day(os.stat(sp500_list_file)):
                return
        except:
            pass

        try:
            #Get S&P500 list from the data provider
            cache_token = None
            if file_exists and sp500_etag_file.exists():
                #Check if file unchanged by using etag file
                cache_token = sp500_etag_file.read_text().strip()

            sp500, new_cache_token = provider.get_sp500_constituents(cache_token)
            if sp500 is None:
                #Unchanged; update timestamp so same-day check skips fetch for rest of the day
                sp500_list_file.touch()
                return

            #File most likely changed; sanity check before overwriting existing list
            sp500 = gds.validate_sp500_list(sp500)

            #Save the history for reference and processing
            gdst.save_csv(sp500, sp500_list_file, index=False)

            #Save S&P500 as a watchlist
            root_path = Path(f'{path}/../..')
            gdst.save_csv(sp500.Symbol, root_path / f'SP500_watchlist.csv', index=False)

            if new_cache_token:
                sp500_etag_file.write_text(new_cache_token)
            elif sp500_etag_file.exists():
                #Stale etag must not be used against a different list source
                sp500_etag_file.unlink()
        except Exception as e:
            if file_exists:
                #Don't abort data scraping; continue with existing list
                print(f'WARNING: Failed to fetch S&P500 list ({e}); using existing list')
            else:
                raise

        return

    def aggregate_scores(self, symbols_list, wl_name):

        #Get the watchlist length
        watchlist_len = len(symbols_list)

        #Get the tickers dir path
        p = get_tickers_dir()

        #Pattern for note
        pattern_for_note = re.compile(r'(Note):([\s]*[A-Z]*[_]*[A-Z]*[_]*[A-Z]*[_]*[A-Z]*[_]*[A-Z]*[_]*[A-Z]*)')

        df_b = pd.DataFrame(columns=get_gscores_results_df_columns(), index=range(watchlist_len))

        i = 0
        for symbol in symbols_list:
            try:
                path = p / f'{symbol}'
                df_gscores = pd.read_csv(path / f'{symbol}_gscores.csv', index_col='Unnamed: 0')
                df_b.loc[i, "Ticker"] = symbol
                df_b.loc[i, "sh_gscore"] = df_gscores.SH_gScore[0]
                #No SCI_gScore when only SH_gScore is computed
                df_b.loc[i, "sci_gscore"] = df_gscores.SCI_gScore[0] if ('SCI_gScore' in df_gscores.columns) else np.nan

                f = open(path / f'{symbol}_signal.txt', 'r')
                content = f.read()

                matched_string = pattern_for_note.search(content)
                if (matched_string):
                    kw, note = matched_string.groups()
                    df_b.loc[i, "Note"] = note
                else:
                    df_b.loc[i, "Note"] = ''

                f.close()
                i += 1
            except:
                print('\nERROR: Getting stock signals for ', symbol, ': ', sys.exc_info()[0])

        df_b.sort_values('sh_gscore').dropna(how='all').to_csv(p / f'{wl_name}_overall_gscores.csv', index=False)


    def aggregate_pe_data(self):

        path = get_tickers_dir()
        df = pd.read_csv(path / 'SP500/SP500_list.csv')

        #Need to calculate sector-average so rearrange (new index to match the order of df_pe)
        df_sp = df.sort_values('GICS Sector', ignore_index=True)

        df_sp_len = len(df_sp)

        #Create new dataframe for holding trailing/forward PE and their respective sector averages
        df_pe = pd.DataFrame(columns=['TPE', 'FPE', 'LS_AVG_TPE', 'LS_AVG_FPE'], index=range(df_sp_len))

        i = 0
        #Get all symbols in list
        symbols = list(df_sp['Symbol'])

        for symbol in symbols:
            try:
                df_summ = pd.read_csv(path / f'{symbol}/{symbol}_summary.csv')
                tpe = df_summ['trailingPE'][0]
                fpe = df_summ['forwardPE'][0]

                #df_sp Symbols are arranged based on sectors so same order will be in df_pe
                df_pe.loc[i, "TPE"] = tpe
                df_pe.loc[i, "FPE"] = fpe

            except:
                df_pe.loc[i, "TPE"] = 0
                df_pe.loc[i, "FPE"] = 0

            i += 1

        #Extract unique sectors
        sectors = df_sp['GICS Sector'].drop_duplicates()
        sector_list = []

        #Calculate average and save for each sector; also save sectors
        i = 0
        new_tpe = 0
        new_fpe = 0

        sector_fields = list(df_sp['GICS Sector'])
        len_sector_fields = len(sector_fields)
        tpes = list(df_pe['TPE'])
        fpes = list(df_pe['FPE'])

        for sector in sectors:
            sector_list.append(sector)
            curr_sector_tpe = 0
            curr_sector_tpe_count = 0
            curr_sector_fpe = 0
            curr_sector_fpe_count = 0
            start_index = i
            while (sector_fields[i] == sector):
                new_tpe = tpes[i]
                new_fpe = fpes[i]
                i += 1

                if (new_tpe > 0):
                    curr_sector_tpe_count += 1
                    curr_sector_tpe += new_tpe

                if (new_fpe > 0):
                    curr_sector_fpe_count += 1
                    curr_sector_fpe += new_fpe

                if (i == len_sector_fields):
                    break

            end_index = i
            curr_sector_tpe_avg = 0
            curr_sector_fpe_avg = 0

            if (curr_sector_tpe_count):
                curr_sector_tpe_avg = curr_sector_tpe / curr_sector_tpe_count

            if (curr_sector_fpe_count):
                curr_sector_fpe_avg = curr_sector_fpe / curr_sector_fpe_count


            #Save average values at all indices for this sector
            df_pe.loc[start_index:end_index, "LS_AVG_TPE"] = curr_sector_tpe_avg
            df_pe.loc[start_index:end_index, "LS_AVG_FPE"] = curr_sector_fpe_avg


        #New data frame with columns from PE dataframe joined
        df_sp = df_sp.join(df_pe)

        #Drop unwanted fields
        df_sp = df_sp.dropna(axis=0, how='all')

        #Rearrange based on ticker symbol
        df_sp = df_sp.sort_values('Symbol')

        #Save for later reference and processing
        df_sp.to_csv(path / 'SP500/SP500_SEC_PES.csv', index=False)

    def get_sp500_closing_data(self, provider=None):

        path = get_tickers_dir()

        try:
            #Get full S&P500 data from the data provider
            #Used for analysis and as benchmark for actual S&P500 returns
            gsh.get_sp500_history(path / 'SP500', provider)
        except:
            print('Get SP500 closing data failed')

    def get_sp500_actual_return(self, start_date, end_date):

        path = get_tickers_dir()

        try:
            #SP500 closing data; index by date only (drop time and timezone)
            #Read once per instance as backtesting calls this for every sell transaction
            sp500_closing_data = getattr(self, 'sp500_closing_data', None)
            if sp500_closing_data is None:
                sp500_closing_data = pd.read_csv(path / 'SP500/SP500_history.csv', usecols=['Date', 'Close'])
                sp500_closing_data['Date'] = sp500_closing_data['Date'].str.split(' ').str[0]
                sp500_closing_data = sp500_closing_data.set_index('Date')
                self.sp500_closing_data = sp500_closing_data
            try:
                start_val = sp500_closing_data.Close[start_date]
            except:
                print(f'Failed to get SP500 closing price data for date {start_date}')
                return np.nan

            try:
                end_val = sp500_closing_data.Close[end_date]
            except:
                print(f'Failed to get SP500 closing price data for date {end_date}')
                return np.nan

            #Get actual return percentage
            actual_pct_return = ((end_val - start_val)*100/start_val)

            return round(actual_pct_return, 3)
        except:
            print(f'Get SP500 actual return failed for dates {start_date} and {end_date}')
            return np.nan

    def get_5y_ppct(self, path, tsymbol):
        mtdpy, mtd5y = get_min_trading_days()
        try:
            df_pp = pd.read_csv(path / f'{tsymbol}_pp.csv')
        except:
            print(f'Error opening price projection data for {tsymbol}')
            raise ValueError('Price projection error')

        try:
            df = pd.read_csv(path / f'{tsymbol}_history.csv')
        except:
            print(f'Error opening gscores files for {tsymbol}')
            raise ValueError('History error')

        #Get last price
        lp = df.Close[len(df)-1]
        pp_len = len(df_pp)

        if (pp_len < mtd5y):
            print(f'Not enough projection data for {tsymbol}')
            raise ValueError('Not enough projection data')

        #Get last projection
        m5ypep = round(df_pp.middle_quantile[pp_len-1], 3)

        #Calculate the percentage return for easy comparison
        m5ypep_pct = round((((m5ypep - lp)*100)/lp), 3)

        return m5ypep, m5ypep_pct

    def aggregate_peps(self, symbols_list):

        #Create a dataframe to save tickers and their associated moving estimated projected 5Y returns
        df_pep = pd.DataFrame(columns=['Ticker', 'M5YPEP', 'M5YPEP_PCT'], index=range(len(symbols_list)+1))

        i = 0

        tickers_dir = get_tickers_dir()

        for tsymbol in symbols_list:
            try:
                path = tickers_dir / f'{tsymbol}'
                try:
                    m5ypep, m5ypep_pct = self.get_5y_ppct(path, tsymbol)
                except:
                    continue

                df_pep.loc[i, "Ticker"] = f'{tsymbol}'
                df_pep.loc[i, "M5YPEP"] = m5ypep
                df_pep.loc[i, "M5YPEP_PCT"] = m5ypep_pct

                i += 1
            except:
                print('\nERROR: extracting estimated projections for ', tsymbol, ': ', sys.exc_info()[0])


        #Back to base dir
        p = tickers_dir

        tsymbol = 'SP500'
        try:
            m5ypep, m5ypep_pct = self.get_5y_ppct(p / f'{tsymbol}', tsymbol)
        except:
            print(f'S&P500 Price projection error')
        else:
            df_pep.loc[i, "Ticker"] = tsymbol
            df_pep.loc[i, "M5YPEP"] = m5ypep
            df_pep.loc[i, "M5YPEP_PCT"] = m5ypep_pct

        #Save a sorted (by return percentage) list for convenient reference
        df_pep.sort_values('M5YPEP_PCT').dropna(how='all').to_csv(p / 'MPEP.csv', index=False)

    def summarize_todays_actions(self, symbols_list):

        #Get today's date (in market time)
        today = gmt.market_today()
        today_year = today.year
        today_month = today.month
        today_day = today.day

        #Create a dataframe to save tickers and their associated actions
        df_actions = pd.DataFrame(columns=['Ticker', 'Price', 'Action', 'Quantity', 'Risk_Appetite', 'Term'], index=range(len(symbols_list)<<1))

        #Init loop params
        term = ('short', 'long')
        risk = ('medium', 'high')

        i = 0

        tickers_dir = get_tickers_dir()
        for tsymbol in symbols_list:
            path = tickers_dir / f'{tsymbol}'
            for iterm in term:
                for risk_level in risk:
                    try:
                        bactesting_st_data = pd.read_csv(path / f'{tsymbol}_gtrades_stats_{iterm}_term_{risk_level}_risk_appetite.csv', index_col='Unnamed: 0')
                        bt_st_data_len = len(bactesting_st_data)
                        last_action_index = bt_st_data_len-2
                        last_action_date = bactesting_st_data.Date.iloc[last_action_index].split(' ')[0].split('-')
                        if ((today_year == int(last_action_date[0])) and (today_month == int(last_action_date[1])) and (today_day == int(last_action_date[2]))):
                            #Today's action
                            df_actions.loc[i, 'Ticker'] = f'{tsymbol}'
                            df_actions.loc[i, 'Price'] = bactesting_st_data.Price.iloc[last_action_index]
                            df_actions.loc[i, 'Action'] = bactesting_st_data.Action.iloc[last_action_index]
                            df_actions.loc[i, 'Quantity'] = bactesting_st_data.Quantity.iloc[last_action_index]
                            df_actions.loc[i, 'Term'] = f'{iterm}_term'
                            df_actions.loc[i, 'Risk_Appetite'] = f'{risk_level}_risk_appetite'
                            i += 1
                    except:
                        print(f'Failed to open {tsymbol}_gtrades_stats_{iterm}_term_{risk_level}_risk_appetite.csv')

        #Back to base dir
        p = tickers_dir

        #Save a sorted (by ticker symbol) list for convenient reference
        df_actions.sort_values('Ticker').dropna(how='all').to_csv(p / 'Todays_Actions.csv', index=False)

        return
