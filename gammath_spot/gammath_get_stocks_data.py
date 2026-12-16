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
try:
    from gammath_spot import gammath_get_stocks_summary as gss
    from gammath_spot import gammath_get_stocks_financials as gsf
    from gammath_spot import gammath_get_stocks_history as gsh
    from gammath_spot import gammath_get_stocks_options_data as gso
    from gammath_spot import gammath_get_stocks_sentiments as gssn
    from gammath_spot import gammath_get_stocks_analyst_ratings as gsar
#    from gammath_spot import gammath_get_stcktwts as ggstw
#    from gammath_spot import gammath_get_stocks_calendar as gsc
    from gammath_spot import gammath_utils as gut
    from gammath_spot import gammath_data_provider as gdp
#    from gammath_spot import bardgen_stock_news as bgsn
except:
    import gammath_get_stocks_summary as gss
    import gammath_get_stocks_financials as gsf
    import gammath_get_stocks_history as gsh
    import gammath_get_stocks_options_data as gso
    import gammath_get_stocks_sentiments as gssn
    import gammath_get_stocks_analyst_ratings as gsar
#    import gammath_get_stcktwts as ggstw
#    import gammath_get_stocks_calendar as gsc
    import gammath_utils as gut
    import gammath_data_provider as gdp
#    import bardgen_stock_news as bgsn

#What the scraper gets for each stock (default: everything):
#  SCRAPE_HISTORY: price history (used by the stock history based gScore: SH_gScore)
#  SCRAPE_DETAILS: summary, financials, options, news sentiment and analyst ratings data (used by SCI_gScore and the
#  signals)
#A data provider with a limited API call budget can get the history of all stocks and the details for a subset only.
SCRAPE_HISTORY = 'history'
SCRAPE_DETAILS = 'details'
SCRAPE_ALL = frozenset({SCRAPE_HISTORY, SCRAPE_DETAILS})

class GSD:
    def get_stocks_data(self, tsymbol, provider=None, parts=SCRAPE_ALL):

        #Get data for stock ticker symbol from the data provider (default: Yahoo Finance)
        #parts: what to get (SCRAPE_HISTORY and/or SCRAPE_DETAILS; default: everything)

        if (len(tsymbol) == 0):
            raise ValueError('Invalid ticker symbol')

        tickers_dir = gut.get_tickers_dir()
        path = tickers_dir / f'{tsymbol}'

        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)

        if provider is None:
            provider = gdp.get_default_provider()

        if (SCRAPE_DETAILS in parts):
            self.get_stock_details(tsymbol, provider, path)

        if (SCRAPE_HISTORY in parts):
            try:
                #Get stock history
                result = gsh.get_ticker_history(tsymbol, provider, path)
            except (ValueError, RuntimeError) as e:
                print(f'\nWarning {e} for {tsymbol}')


#        try:
            #Get stocks news headlines
#            bgsn.get_stock_news_headlines(tsymbol, path)
#        except:
#            print(f'\nCould not get stock news headlines for {tsymbol}')

        #Release per-symbol provider resources
        provider.release(tsymbol)
        return

    def get_stock_details(self, tsymbol, provider, path):

        #Get summary, financials, options, news sentiment and analyst ratings data
        try:
            #Get stock info
            gss.get_ticker_summary(tsymbol, provider, path)

        except ValueError:
            print(f'Error while getting stock summary for {tsymbol}')

        try:
            #Get stock financials
            gsf.get_ticker_financials(tsymbol, provider, path)
        except ValueError:
            print(f'Error while getting stock financial data for {tsymbol}')

        #Skip options data if the provider doesn't have it
        if provider.supports_options():
            try:
                #Get stock options data
                gso.get_options_data(tsymbol, provider, path)
            except (ValueError, RuntimeError) as e:
                print(f'\nWarning {e} for {tsymbol}')

        #Skip news sentiment data if the provider doesn't have it
        if provider.supports_sentiments():
            try:
                #Get stock news sentiment data
                gssn.get_sentiments_data(tsymbol, provider, path)
            except (ValueError, RuntimeError) as e:
                print(f'\nWarning {e} for {tsymbol}')

        #Skip analyst ratings if the provider doesn't have them for this stock
        if provider.supports_analyst_ratings(tsymbol):
            try:
                #Get stock analyst ratings
                gsar.get_analyst_ratings_data(tsymbol, provider, path)
            except (ValueError, RuntimeError) as e:
                print(f'\nWarning {e} for {tsymbol}')
