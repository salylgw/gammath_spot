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

import argparse
import time
import threading, queue
try:
    from gammath_spot import gammath_utils as gut
    #Limit numerical libraries to one thread per process (child processes inherit it)
    gut.limit_threads_per_process()
    from gammath_spot import gammath_get_stocks_data as ggsd
    from gammath_spot import gammath_data_provider as gdp
except ImportError:
    import gammath_utils as gut
    gut.limit_threads_per_process()
    import gammath_get_stocks_data as ggsd
    import gammath_data_provider as gdp

#Max seconds scraping a single ticker may take before termination
TIMEOUT = 120

def do_ticker_scraping(sym, provider, parts=ggsd.SCRAPE_ALL):
    #Runs in a child process
    ggsd.GSD().get_stocks_data(sym, provider, parts)

def run_scraper(sf_name, info_queue, provider=None, parts=ggsd.SCRAPE_ALL):
    #provider: gammath_data_provider.DataProvider instance to get the data from (default: Yahoo Finance)
    #parts: what to get for each stock (gammath_get_stocks_data SCRAPE_HISTORY and/or SCRAPE_DETAILS; default: everything)
    #  History: fear gauges, S&P500 closing data and price history of each stock
    #  Details: S&P500 list, each stock's summary/financials/options/news sentiment data, and S&P500 sector P/E data
    #The output files are in the same format irrespective of the provider
    #Read the watchlist
    try:
        rows_count, symbols = gut.read_watchlist_symbols(sf_name)
    except Exception as e:
        print(f'ERROR: Failed to read watchlist ({e}). See sample_watchlist.csv for example')
        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Scraper', 0)
        return

    print('\nStart Time: ', time.strftime('%x %X'), '\n')

    try:
        if provider is None:
            provider = gdp.get_default_provider()

        parts = frozenset(parts)
        unknown = parts - ggsd.SCRAPE_ALL
        if (unknown or (not parts)):
            raise ValueError(f'Invalid scraper parts: {sorted(parts)}')

        #Instantiate GUTILS class
        gutils = gut.GUTILS()

        if (ggsd.SCRAPE_HISTORY in parts):
            #Fetch fear gauge
            gutils.get_fg(provider)

        if (ggsd.SCRAPE_DETAILS in parts):
            #Fetch and save S&P500 list.
            gutils.get_sp500_list(provider)

        if (ggsd.SCRAPE_HISTORY in parts):
            #Fetch S&P500 closing data.
            gutils.get_sp500_closing_data(provider)

        print(f'\n{gut.get_usable_cpu_count()} usable CPUs\n')

        #One process per ticker symbol
        gut.run_tickers_in_parallel(symbols, rows_count, do_ticker_scraping, (provider, parts), info_queue, 'Scraper', TIMEOUT)

        if (ggsd.SCRAPE_DETAILS in parts):
            #Aggregate and save PE data
            gutils.aggregate_pe_data()

        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Scraper', (rows_count+1))
    except Exception as e:
        print(f'ERROR: Data scraping failed: {e}')

        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Scraper', 0)

    print('\nEnd Time: ', time.strftime('%x %X'), '\n')

def main():
    """
    Main function to scrape the web and collect data necessary for analyzing and computing gScores for each stock in the provided watchlist. It saves the collected data in tickers/<ticker_symbol> directory.
    """

    #Avoiding to check number of args as if watchlist is not there then there will be an exception anyway
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("watchlist", help="A CSV file as watchlist. e.g. sample_watchlist.csv")
        args = parser.parse_args()

        #Get the watchlist file from pgm argument
        sf_name = args.watchlist
        run_scraper(sf_name, None)
    except:
        print('ERROR: Need valid watch list file name as one argument to this Program. See sample_watchlist.csv')

class GSCRAPER:
    def __init__(self):
        self.scraper_thread = None

    def launch_scraper_thread(self, watchlist, info_queue, provider=None):
        self.scraper_thread = threading.Thread(name='Scraper_main_thread', target=run_scraper, args=(watchlist,info_queue,provider,))
        self.scraper_thread.start()

    def scraper_thread_is_alive(self):
        #Check if thread is alive
        if (self.scraper_thread != None):
            alive = self.scraper_thread.is_alive()
        else:
            alive = False

        return alive

if __name__ == '__main__':
    main()
