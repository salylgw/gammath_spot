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
    from gammath_spot import gammath_backtesting as gbt
except ImportError:
    import gammath_utils as gut
    gut.limit_threads_per_process()
    import gammath_backtesting as gbt

#Max seconds backtesting a single ticker may take before termination
TIMEOUT = 60

def do_ticker_backtest(sym, backtester):
    #Runs in a child process
    gbt.GBT(backtester).run_backtest(sym)


def run_backtester(sf_name, info_queue, backtester=None):
    #backtester: gammath_backtesting.Backtester instance (backtesting strategy; default: the basic strategy)
    #Read the watchlist
    try:
        rows_count, symbols = gut.read_watchlist_symbols(sf_name)
    except Exception as e:
        print(f'ERROR: Failed to read watchlist ({e}). See sample_watchlist.csv for example')

        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Backtester', 0)
        return

    print('\nStart Time: ', time.strftime('%x %X'), '\n')

    try:
        print(f'\n{gut.get_usable_cpu_count()} usable CPUs\n')

        if backtester is None:
            backtester = gbt.get_default_backtester()

        print(f'Backtesting strategy: {backtester.get_name()}\n')

        #One process per ticker symbol
        gut.run_tickers_in_parallel(symbols, rows_count, do_ticker_backtest, (backtester,), info_queue, 'Backtester', TIMEOUT)

        #Instantiate GUTILS class
        gutils = gut.GUTILS()

        #Summarize today's actions
        gutils.summarize_todays_actions(symbols)

        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Backtester', (rows_count+1))
    except Exception as e:
        print(f'ERROR: Backtesting failed: {e}')
        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Backtester', 0)

    print('\nEnd Time: ', time.strftime('%x %X'), '\n')


def main():
    """
    Main function to do backtesting on provided watchlist. For each stock, it processes (based on a strategy you implement/use) the data collected by scraper app and processes the stock history based gScore/micro-gScores for approximately last 5 years that from the gscore historian and saves the backtesting stats in respective in tickers/<ticker_symbol>/<ticker_symbol>_bt_stats.csv
    """

    #Avoiding to check number of args as if watchlist is not there then there will be an exception anyway
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("watchlist", help="A CSV file as watchlist. e.g. sample_watchlist.csv")
        args = parser.parse_args()

        #Get the watchlist file from pgm argument
        sf_name = args.watchlist
        run_backtester(sf_name, None)
    except:
        print('ERROR: Need valid watch list file name as one argument to this Program. See sample_watchlist.csv')


class GBACKTESTER:
    def __init__(self):
        self.backtester_thread = None

    def launch_backtester_thread(self, watchlist, info_queue, backtester=None):
        self.backtester_thread = threading.Thread(name='Backtester_main_thread', target=run_backtester, args=(watchlist,info_queue,backtester,))
        self.backtester_thread.start()

    def backtester_thread_is_alive(self):
        #Check if thread is alive
        if (self.backtester_thread != None):
            alive = self.backtester_thread.is_alive()
        else:
            alive = False

        return alive


if __name__ == '__main__':
    main()
