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

#Market data providers for the scraper.
#
#A provider only fetches data and returns it as pandas objects. It never writes files.
#The gammath_get_stocks_* modules (and GUTILS) own all file handling (caching, incremental
#history updates, file names) and normalize every provider's output via gammath_data_standardizer
#so that the files under tickers/ have the same format irrespective of the data source.
#
#To use a different data source, subclass DataProvider and pass an instance to
#gammath_stocks_data_scraper.run_scraper() (or GSCRAPER.launch_scraper_thread()).
#
#Provider requirements:
#  - Instances must be picklable: the scraper runs one process per ticker (spawn start method)
#    and the provider is pickled into each process. Keep only plain configuration (e.g. API keys)
#    as state and create network sessions/handles lazily.
#  - Set a unique name (class attribute 'name'). It is saved with the scraped data and a change of
#    provider makes the pipeline recompute all history based data.
#  - Return data in the shapes documented on each method below. Raise an exception (or return
#    None/empty where documented) when data is unavailable.

import warnings

#Pandas4Warning only exists in pandas 3.x (Python 3.11+); skip the filter on older pandas
try:
    from pandas.errors import Pandas4Warning
    warnings.filterwarnings('ignore', category=Pandas4Warning)
except ImportError:
    pass

from io import StringIO
import pandas as pd
import requests

#Logical index names used by the scraper; each provider maps them to its own symbols
INDEX_SP500 = 'SP500'   #S&P500 index
INDEX_VIX = 'VIX'       #CBOE S&P500 volatility index
INDEX_VXD = 'VXD'       #CBOE DJIA volatility index
INDEX_VXN = 'VXN'       #CBOE NASDAQ-100 volatility index

#Fear gauge market used for stocks whose market has no fear gauge (or isn't known). Its fear gauge is INDEX_VIX.
DEFAULT_FG_MARKET = 'SP500'

class DataProvider:
    """
    Base class for market data providers. See module comments for requirements.
    """

    #Unique name of the provider (saved with the data; a change of provider triggers recomputation of history based data)
    name = None

    def get_name(self):
        return self.name or type(self).__name__

    #Default source for the S&P500 constituents list
    SP500_LIST_URL = 'https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv'

    def get_history(self, tsymbol):
        """
        Full (maximum available) daily price history for a stock, with all prices adjusted for splits and dividends.

        Returns DataFrame indexed by date (DatetimeIndex; tz-aware or naive in market time; see gammath_market_time)
        with columns Open, High, Low, Close, Volume and optionally Dividends, Stock Splits
        (filled with 0 if not provided). Extra columns are kept after these.
        """
        raise NotImplementedError

    def get_index_history(self, index_name):
        """
        Full daily history for one of the INDEX_* logical names or a fear gauge index name returned by
        get_fear_gauges(). Same format as get_history().
        """
        raise NotImplementedError

    def get_fear_gauges(self):
        """
        Broad market fear gauges (volatility indices) available from the provider.

        Returns dict {market: index_name}. market is a short name (letters, digits, '_' or '-'; used in file names,
        e.g. 'NIFTY50') and index_name is passed to get_index_history(). DEFAULT_FG_MARKET (INDEX_VIX) is always
        fetched and need not be included. Called once per scraper run; providers may obtain the list from their data source.
        """
        return {DEFAULT_FG_MARKET: INDEX_VIX}

    def get_fear_gauge_market(self, tsymbol):
        """
        Fear gauge market (key of get_fear_gauges()) of the market the stock trades in, or None if the stock's
        market has no fear gauge or isn't known (DEFAULT_FG_MARKET is used).
        """
        return None

    def get_fear_gauge_calendar(self, market):
        """
        Index whose trading days are the trading days of the fear gauge market (key of get_fear_gauges()), or None
        if not known. Passed to get_index_history() (an INDEX_* logical name or a provider index symbol).
        Fear gauge values on other days (e.g. volatility indices published on exchange holidays) are dropped so that
        the fear gauge lines up with the market's trading days, so the index history must not miss any trading days.
        None keeps all fear gauge values.
        """
        return INDEX_SP500 if (market == DEFAULT_FG_MARKET) else None

    def get_summary(self, tsymbol):
        """
        Returns dict with (any subset of) keys: trailingPE, forwardPE, shortRatio, pegRatio, currentRatio,
        quickRatio, beta, heldPercentInstitutions, heldPercentInsiders, priceToBook, state, country.
        Missing keys are saved as 0 (or '' for state/country). Holdings are fractions (0.66 = 66%).
        """
        raise NotImplementedError

    def supports_options(self):
        """
        True if the provider has options data. If False, the scraper skips options data (no options files are saved
        and the open interest part of the options gScore is neutral).
        """
        return True

    def get_option_expiries(self, tsymbol):
        """
        Returns list of option expiry dates as 'YYYY-MM-DD' strings, nearest first. Empty if no options.
        """
        return []

    def get_option_chain(self, tsymbol, expiry):
        """
        Returns (calls, puts) DataFrames for the expiry; each must have at least strike and openInterest columns.
        """
        raise NotImplementedError

    def supports_sentiments(self):
        """
        True if the provider has sentiments data. If False, the scraper skips sentiment data (no sentiment file
        is saved) and the analysis skips the sentimenta analysis.
        """
        return False

    def get_sentiments(self, tsymbol):
        """
        Sentiments for the stock. Only called if supports_sentiments() is True.

        Returns DataFrame with columns date ('YYYY-MM-DD'), count (number of articles) and normalized
        (sentiment, -1 to 1). Empty if no sentiment data.
        """
        raise NotImplementedError

    def get_sentiment_analysis(self, tsymbol, sentiments):
        """
        Sentiment indicator computed from the data returned by get_sentiments() (as saved by the scraper).
        Only called by the analysis if supports_sentiments() is True. Provider specific; returns dict or None.
        """
        raise NotImplementedError

    def supports_analyst_ratings(self, tsymbol):
        """
        True if the provider has analyst ratings for the stock. If False, the scraper skips analyst ratings for it
        (no analyst ratings file is saved).
        """
        return False

    def get_analyst_ratings(self, tsymbol):
        """
        Analyst ratings for the stock. Only called if supports_analyst_ratings(tsymbol) is True.

        Returns dict with (any subset of) keys: rating (consensus rating), target_price (consensus target price),
        strong_buy, buy, hold, sell, strong_sell (number of analysts). Empty if no analyst ratings.
        """
        raise NotImplementedError

    def get_quarterly_balance_sheet(self, tsymbol):
        """
        Optional. Returns DataFrame (line items as rows, quarter dates as columns) or None if not supported.
        """
        return None

    def get_quarterly_cash_flow(self, tsymbol):
        """
        Optional. Same format as get_quarterly_balance_sheet().
        """
        return None

    def get_quarterly_financials(self, tsymbol):
        """
        Optional. Quarterly income statement. Same format as get_quarterly_balance_sheet().
        """
        return None

    def get_sp500_constituents(self, cache_token=None):
        """
        S&P500 constituents list.

        cache_token: token returned by a previous call (e.g. HTTP ETag) or None. It may have been issued by a
        different provider, so a provider that does not support or recognize it should ignore it and return the list.

        Returns (df, new_cache_token). df is None if the list is unchanged since cache_token was issued,
        else a DataFrame with at least Symbol and GICS Sector columns.
        Default implementation fetches the list from GitHub; providers may override.
        """
        headers = {}
        if cache_token:
            #Check if file unchanged by using etag
            headers['If-None-Match'] = cache_token

        response = requests.get(self.SP500_LIST_URL, headers=headers, timeout=30)
        if response.status_code == 304:
            return None, cache_token

        response.raise_for_status()

        return pd.read_csv(StringIO(response.text)), response.headers.get('ETag')

    def release(self, tsymbol):
        """
        Release any per-symbol resources once the scraper is done with tsymbol.
        """
        return

class YahooProvider(DataProvider):
    """
    Yahoo Finance data provider (via yfinance). Default provider.
    """

    name = 'yahoo'

    INDEX_SYMBOLS = {INDEX_SP500: '^GSPC', INDEX_VIX: '^VIX', INDEX_VXD: '^VXD', INDEX_VXN: '^VXN'}

    #Fear gauges available from Yahoo Finance: {market: Yahoo symbol of its volatility index}
    #(Yahoo doesn't have VSTOXX, VHSI, Nikkei VI, VKOSPI, etc.)
    FEAR_GAUGE_SYMBOLS = {
        DEFAULT_FG_MARKET: '^VIX',  #United States (CBOE VIX)
        'NIFTY50': '^INDIAVIX',     #India (NSE India VIX)
        'ASX200': '^AXVI',          #Australia (S&P/ASX 200 VIX)
    }

    #Yahoo ticker symbol exchange suffix (e.g. RELIANCE.NS) to fear gauge market
    SUFFIX_FG_MARKETS = {
        'NS': 'NIFTY50',    #National Stock Exchange of India
        'BO': 'NIFTY50',    #Bombay Stock Exchange
        'AX': 'ASX200',     #Australian Securities Exchange
    }

    def __init__(self):
        self._tickers = {}

    def __getstate__(self):
        #yfinance handles are not sent to other processes; they are recreated on demand
        state = self.__dict__.copy()
        state['_tickers'] = {}
        return state

    def _ticker(self, symbol):
        ticker = self._tickers.get(symbol)
        if ticker is None:
            import yfinance as yf
            try:
                ticker = yf.Ticker(symbol)
            except Exception as e:
                raise RuntimeError(f'Failed to create Yahoo ticker handle for {symbol}') from e
            self._tickers[symbol] = ticker
        return ticker

    def _history(self, symbol):
        #Get maximum stock history using max-period
        return self._ticker(symbol).history(period='max', interval='1d', actions=True, auto_adjust=True)

    def get_history(self, tsymbol):
        return self._history(tsymbol)

    def get_index_history(self, index_name):
        #Logical index names, else Yahoo index symbol (fear gauges)
        symbol = self.INDEX_SYMBOLS.get(index_name, index_name)
        if (not symbol.startswith('^')):
            raise ValueError(f'Unknown index {index_name}')
        history = self._history(symbol)
        self.release(symbol)
        return history

    def get_fear_gauges(self):
        return dict(self.FEAR_GAUGE_SYMBOLS)

    def get_fear_gauge_market(self, tsymbol):
        #US stocks have no suffix (e.g. AAPL, BRK-B)
        tsymbol = str(tsymbol).strip().upper()
        if ('.' not in tsymbol):
            return None
        return self.SUFFIX_FG_MARKETS.get(tsymbol.rsplit('.', 1)[1])

    #get_fear_gauge_calendar(): default (S&P500 trading days for the VIX). Yahoo's ^VIX has values on some US market
    #holidays. Yahoo's ^NSEI and ^AXJO histories miss some trading days (so they can't be used as trading calendars)
    #and Yahoo's ^INDIAVIX and ^AXVI have no values on exchange holidays, so those fear gauges are kept as is.

    def get_summary(self, tsymbol):
        return self._ticker(tsymbol).info

    def get_option_expiries(self, tsymbol):
        return list(self._ticker(tsymbol).options)

    def get_option_chain(self, tsymbol, expiry):
        options = self._ticker(tsymbol).option_chain(expiry)
        return options.calls, options.puts

    def get_quarterly_balance_sheet(self, tsymbol):
        return self._ticker(tsymbol).quarterly_balancesheet

    def get_quarterly_cash_flow(self, tsymbol):
        return self._ticker(tsymbol).quarterly_cashflow

    def get_quarterly_financials(self, tsymbol):
        return self._ticker(tsymbol).quarterly_financials

    def release(self, tsymbol):
        self._tickers.pop(tsymbol, None)

def get_default_provider():
    return YahooProvider()

