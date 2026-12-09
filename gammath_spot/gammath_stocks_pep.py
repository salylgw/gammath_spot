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
    from gammath_spot import gammath_lpep as glpep
except ImportError:
    import gammath_utils as gut
    gut.limit_threads_per_process()
    import gammath_lpep as glpep

#Max seconds price projection of a single ticker (or S&P500) may take before termination
TIMEOUT = 60

def do_ticker_projection(sym):
    #Runs in a child process
    glpep.GPEP().get_gbm_estimated_projection(sym)

def do_sp500_projection():
    #Runs in a child process (for matplotlib main thread issue)
    glpep.GPEP().sp500_gbm_pep()

def run_projector(sf_name, info_queue):

    #Read the watchlist
    try:
        rows_count, symbols = gut.read_watchlist_symbols(sf_name)
    except Exception as e:
        print(f'ERROR: Failed to read watchlist ({e}). See sample_watchlist.csv for example')
        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Projector', 0)
        return

    print('\nStart Time: ', time.strftime('%x %X'), '\n')

    try:
        print(f'\n{gut.get_usable_cpu_count()} usable CPUs\n')

        #One process per ticker symbol
        gut.run_tickers_in_parallel(symbols, rows_count, do_ticker_projection, (), info_queue, 'Projector', TIMEOUT)

        #Instantiate GUTILS class
        gutils = gut.GUTILS()

        #Generate 5Y estimated projection for S&P500
        #Run S&P500 projection in its own process (for matplotlib main thread issue)
        gut.run_jobs_in_parallel([('SP500', do_sp500_projection, ())], timeout=TIMEOUT)

        #Aggregate a sorted list of moving 5Y estimated projected returns
        gutils.aggregate_peps(symbols)

        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Projector', (rows_count+1))
    except Exception as e:
        print(f'ERROR: Price estimation and projection failed: {e}')
        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Projector', 0)

    print('\nEnd Time: ', time.strftime('%x %X'), '\n')

def main():
    """
    Main function to compute price projection for each stock in the provided watchlist (and S&P500) using Geometric Brownian Motion (GBM)
    simulations of approximately 5 years. The projected 25th, 50th and 75th percentile prices are saved in
    tickers/<ticker_symbol>/<ticker_symbol>_pp.csv (tickers/SP500/SP500_pp.csv for S&P500).
    A summary of projected 5Y prices and percentage returns (sorted by return) is saved in tickers/MPEP.csv.
    """

    #Avoiding to check number of args as if watchlist is not there then there will be an exception anyway
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("watchlist", help="A CSV file as watchlist. e.g. sample_watchlist.csv")
        args = parser.parse_args()

        #Get the watchlist file from pgm argument
        sf_name = args.watchlist
        run_projector(sf_name, None)
    except:
        print('ERROR: Need valid watch list file name as one argument to this Program. See sample_watchlist.csv')


class GPROJECTOR:
    def __init__(self):
        self.projector_thread = None

    def launch_projector_thread(self, watchlist, info_queue):
        self.projector_thread = threading.Thread(name='Projector_main_thread', target=run_projector, args=(watchlist,info_queue,))
        self.projector_thread.start()

    def projector_thread_is_alive(self):
        #Check if thread is alive
        if (self.projector_thread != None):
            alive = self.projector_thread.is_alive()
        else:
            alive = False

        return alive

if __name__ == '__main__':
    main()
