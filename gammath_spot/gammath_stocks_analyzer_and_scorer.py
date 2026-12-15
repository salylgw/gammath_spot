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
    from gammath_spot import gammath_stocks_analysis as gsa
except ImportError:
    import gammath_utils as gut
    gut.limit_threads_per_process()
    import gammath_stocks_analysis as gsa

#Max seconds analysis and scoring of a single ticker (or S&P500) may take before termination
TIMEOUT = 60

def do_ticker_analysis_and_scoring(sym, generate_charts, sh_only=False):
    #Runs in a child process
    gsa.GSA().do_stock_analysis_and_compute_score(sym, sh_only, generate_charts, save_gscores=True)

def do_sp500_analysis(generate_charts):
    #Runs in a child process (for matplotlib main thread issue)
    gsa.GSA().do_sp500_analysis(generate_charts)

def run_analyzer_and_scorer(sf_name, info_queue, generate_charts=False, sh_only=False):
    #sh_only: compute only the stock history based gScore (SH_gScore; needs only the price history). The saved
    #gScores then have no SCI_gScore (e.g. for stocks whose details weren't scraped)

    #Read the watchlist
    try:
        rows_count, symbols = gut.read_watchlist_symbols(sf_name)
    except Exception as e:
        print(f'ERROR: Failed to read watchlist ({e}). See sample_watchlist.csv for example')

        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Scorer', 0)
        return

    print('\nStart Time: ', time.strftime('%x %X'), '\n')

    try:
        print(f'\n{gut.get_usable_cpu_count()} usable CPUs\n')

        #One process per ticker symbol
        gut.run_tickers_in_parallel(symbols, rows_count, do_ticker_analysis_and_scoring, (generate_charts, sh_only), info_queue, 'Scorer', TIMEOUT)

        #Instantiate GUTILS class
        gutils = gut.GUTILS()

        #Aggregate scores and generate a gscores summary
        gutils.aggregate_scores(symbols, sf_name.split('.')[0])

        #Run S&P500 analysis in its own process (for matplotlib main thread issue)
        gut.run_jobs_in_parallel([('SP500', do_sp500_analysis, (generate_charts,))], timeout=TIMEOUT)

        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Scorer', (rows_count+1))
    except Exception as e:
        print(f'ERROR: Analysis and Scoring failed: {e}')

        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Scorer', 0)

    print('\nEnd Time: ', time.strftime('%x %X'), '\n')

def main():
    """
    Main function to analyze and compute score for each stock in the provided watchlist. For each stock, it processes the data collected by scraper app, computes the score and saves score and useful signals in tickers/<ticker_symbol>. List of all gScores is in tickers/<watchlist_name>_overall_gscores.csv
    """

    #Avoiding to check number of args as if watchlist is not there then there will be an exception anyway
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("watchlist", help="A CSV file as watchlist. e.g. sample_watchlist.csv")
        parser.add_argument("--generate_charts", action="store_true", help="Generate charts (PDFs) for each stock (slower; default is no charts)")
        args = parser.parse_args()

        #Get the watchlist file from pgm argument
        sf_name = args.watchlist
        run_analyzer_and_scorer(sf_name, None, args.generate_charts)
    except:
        print('ERROR: Need valid watch list file name as one argument to this Program. See sample_watchlist.csv')

class GSCORER:
    def __init__(self):
        self.analyzer_and_scorer_thread = None

    def launch_analyzer_and_scorer_thread(self, watchlist, info_queue, generate_charts=False):
        self.analyzer_and_scorer_thread = threading.Thread(name='AnSc_main_thread', target=run_analyzer_and_scorer, args=(watchlist,info_queue,generate_charts,))
        self.analyzer_and_scorer_thread.start()

    def analyzer_and_scorer_thread_is_alive(self):
        #Check if thread is alive
        if (self.analyzer_and_scorer_thread != None):
            alive = self.analyzer_and_scorer_thread.is_alive()
        else:
            alive = False

        return alive

if __name__ == '__main__':
    main()
