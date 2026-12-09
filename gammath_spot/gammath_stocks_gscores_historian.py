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
    #Limit numerical libraries to one thread per process (set at import time like before; child processes inherit it)
    gut.limit_threads_per_process()
    from gammath_spot import gammath_gscores_history as gsh
except ImportError:
    import gammath_utils as gut
    gut.limit_threads_per_process()
    import gammath_gscores_history as gsh

#Max seconds a single ticker history generation may take before termination
TIMEOUT = 600

def do_ticker_history(sym, generate_charts):
    #Runs in a child process
    gsh.GSH().save_gscores_history(sym, generate_charts)

def run_historian(sf_name, info_queue, generate_charts=False):

    #Read the watchlist
    try:
        rows_count, symbols = gut.read_watchlist_symbols(sf_name)
    except Exception as e:
        print(f'ERROR: Failed to read watchlist ({e}). See sample_watchlist.csv for example')

        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Historian', 0)
        return

    print('\nStart Time: ', time.strftime('%x %X'), '\n')

    try:
        print(f'\n{gut.get_usable_cpu_count()} usable CPUs\n')

        #One process per ticker
        gut.run_tickers_in_parallel(symbols, rows_count, do_ticker_history, (generate_charts,), info_queue, 'Historian', TIMEOUT, final_row_ends_progress=True)

        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Historian', rows_count)
    except Exception as e:
        print(f'ERROR: gScores history generation failed: {e}')

        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Historian', 0)

    print('\nEnd Time: ', time.strftime('%x %X'), '\n')


def main():
    """
    Main function to analyze and compute stock history based gScore/micro-gScores for each stock in the provided watchlist. For each stock, it processes the data collected by scraper app, computes the stock history based gScore/micro-gScores for approximately last 5 years and saves respective gScore/micro-gScores in tickers/<ticker_symbol>/<ticker_symbol>_micro_gscores.csv
    """

    #Avoiding to check number of args as if watchlist is not there then there will be an exception anyway
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("watchlist", help="A CSV file as watchlist. e.g. sample_watchlist.csv")
        parser.add_argument("--generate_charts", action="store_true", help="Generate gScores history charts (PDFs) for each stock (slower; default is no charts)")
        args = parser.parse_args()
        #Get the watchlist file from pgm argument
        sf_name = args.watchlist
        run_historian(sf_name, None, args.generate_charts)

    except Exception:
        print('ERROR: Need valid watch list file name as one argument to this Program. See sample_watchlist.csv')

class GHISTORIAN:
    def __init__(self):
        self.historian_thread = None

    def launch_historian_thread(self, watchlist, info_queue, generate_charts=False):
        self.historian_thread = threading.Thread(name='Historian_main_thread', target=run_historian, args=(watchlist,info_queue,generate_charts,))
        self.historian_thread.start()

    def historian_thread_is_alive(self):
        #Check if thread is alive
        if (self.historian_thread != None):
            alive = self.historian_thread.is_alive()
        else:
            alive = False

        return alive

if __name__ == '__main__':
    main()
