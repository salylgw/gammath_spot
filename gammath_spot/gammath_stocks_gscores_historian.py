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
import os

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["VECLIB_MAXIMUM_THREADS"] = "1"
os.environ["NUMEXPR_NUM_THREADS"] = "1"

import argparse
import time
import multiprocessing as mp
from multiprocessing.connection import wait
import threading, queue
try:
    from gammath_spot import gammath_gscores_history as gsh
    from gammath_spot import gammath_utils as gut
except ImportError:
    import gammath_gscores_history as gsh
    import gammath_utils as gut
import pandas as pd
import sys

#Max seconds a single ticker history generation may take termination
TIMEOUT = 240

def do_ticker_history(sym, generate_charts):
    #Runs in a child process. Report errors as text and a non-zero exit code
    #so nothing needs to be pickled back to the parent
    try:
        gsh.GSH().save_gscores_history(sym, generate_charts)
    except Exception as e:
        print(f'Failed to process {sym}: {e}', flush=True)
        sys.exit(1)

def kill_hung_procs(procs):
    #Terminate concurrently
    for proc in procs:
        if proc.is_alive():
            proc.terminate()

    deadline = time.monotonic() + 10.0
    for proc in procs:
        remaining = max(0.0, deadline - time.monotonic())
        proc.join(timeout=remaining)

        if proc.is_alive():
            proc.kill()
            proc.join()
        try:
            proc.close()
        except ValueError:
            pass

def run_historian(sf_name, info_queue, generate_charts=False):

    #Read the watchlist
    try:
        watch_list = pd.read_csv(sf_name)
        if 'Symbol' not in watch_list.columns:
            raise KeyError("Missing 'Symbol' column")
    except Exception as e:
        print(f'ERROR: Failed to read watchlist ({e}). See sample_watchlist.csv for example')

        #Update progress bar (if any)
        gut.send_msg_to_gui_if_thread(info_queue, 'Historian', 0)
        return

    #Drop blanks
    pending_tickers = [str(sym).strip() for sym in watch_list['Symbol'].dropna() if str(sym).strip()]
    if not pending_tickers:
        print('ERROR: Watchlist contains no valid ticker symbols.')
        gut.send_msg_to_gui_if_thread(info_queue, 'Historian', 0)
        return

    print('\nStart Time: ', time.strftime('%x %X'), '\n')

    try:
        #Set the start method for launching parallel processes
        #Python 3.8 onwards 'spawn' is the default method for MacOS and is supported on Linux and Windows
        #so using it for portability. Spawn method is much slower compared to 'fork' method. If there are no unsafe changes made to this project then on MacOS and Linux this can be changed to use 'fork'
        gut.set_child_process_start_method()

        #Get the number of usable CPUs
        cores_to_use = max(1, gut.get_usable_cpu_count())

        print(f'\n{cores_to_use} usable CPUs\n')

        pending_tickers.reverse()
        completed_tickers = 0

        #One process per ticker, up to cores_to_use running at a time.
        #Start the next ticker as soon as any running process exits (instead of waiting for a whole batch).
        #Waiting on process sentinels (rather than using a Pool) means a crashed child can't hang the run.
        active_procs = {}
        try:
            while (pending_tickers or active_procs):
                while (pending_tickers and (len(active_procs) < cores_to_use)):
                    sym = pending_tickers.pop()
                    proc = mp.Process(target=do_ticker_history, args=(sym, generate_charts,))
                    proc.start()
                    active_procs[proc.sentinel] = (proc, sym, time.monotonic())

                #Wakeup if any process exits or when oldest times out
                curr_time = time.monotonic()
                oldest_start = min(start for _, _, start in active_procs.values())
                wait_timeout = max(0.0, TIMEOUT - (curr_time - oldest_start))

                #Finished processes
                for sentinel in wait(list(active_procs), timeout=wait_timeout):
                    proc, sym, _ = active_procs.pop(sentinel)
                    proc.join()
                    if (proc.exitcode != 0):
                        print(f'ERROR: {sym} process exited with code {proc.exitcode}')

                    #Running out of resources so need to close handles and release resources
                    proc.close()
                    completed_tickers += 1


                #Kill hung processes (if any) that exceed timeout
                curr_time = time.monotonic()
                expired = [s for s, (_, _, start) in active_procs.items() if curr_time - start >= TIMEOUT]
                if expired:
                    procs_to_kill = []
                    for sentinel in expired:
                        proc, sym, _ = active_procs.pop(sentinel)
                        print(f'ERROR: {sym} timed out after {TIMEOUT}s. Terminating')
                        procs_to_kill.append(proc)
                        completed_tickers += 1
                    kill_hung_procs(procs_to_kill)

                #Update progress bar
                gut.send_msg_to_gui_if_thread(info_queue, 'Historian', completed_tickers)

        finally:
            #Don't leave orphaned children behind if we bail out early
            kill_hung_procs([proc for proc, sym, _ in active_procs.values()])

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
