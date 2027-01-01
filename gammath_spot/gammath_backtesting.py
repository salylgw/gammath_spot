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

# THIS IS PROVIDED TO MAKE IT EASY FOR BACKTESTING
# Users will need to implement their own strategy in run_basic_backtest function
#
# Backtesting strategies are plug-ins: subclass Backtester and override backtest() (e.g. with a strategy tailored to
# the characteristics of the stock), then pass an instance to gammath_stocks_backtesting.run_backtester() (or
# GBACKTESTER.launch_backtester_thread()). Without one, get_default_backtester() is used: Backtester, i.e. the basic
# strategy in run_basic_backtest().
#
# Backtester requirements:
#  - Instances must be picklable: the backtester runs one process per ticker (spawn start method) and the
#    backtester is pickled into each process. Keep only plain configuration as state.
#  - backtest() saves its results to <tickers dir>/<ticker>/<ticker>_gtrades_stats_<term>_<risk_appetite>_risk_appetite.csv
#    (columns: gut.get_trading_bt_columns()) for each term (short_term, long_term) and risk appetite (medium, high):
#    the backtester's summary of today's actions reads them.

import sys
from pathlib import Path
import pandas as pd
try:
    from gammath_spot import gammath_utils as gut
#    from gammath_spot import gammath_mi_scores as gmis
    from gammath_spot import gammath_mg_pca as gspca
except:
    import gammath_utils as gut
#    import gammath_mi_scores as gmis
    import gammath_mg_pca as gspca


#Default values to cover broadest variety of stocks.
#Should be fine tuned for specific characteristics
MIN_SH_PREMIUM_LEVEL = -0.5
NEUTRAL_SH_LEVEL = 0.0
MIN_SH_DISCOUNT_LEVEL = 0.5

#Following is a basic example of writing your own strategy for backtesting
#This is provided as an example to show one of the ways to do it
#Remember, sell criteria is subjective. The methods shown here could be a way out of a position if one decides to get out; It is not meant to be mandatory sell decision. If one is confident of long-term prospects and if the stock does actually do well then perhaps buy and hold might turn out to be the best strategy
#It is generally expected that in reality, execution of gScore-based strategy would be better than what is used in backtesting since backtesting strategy does not account for news analysis and current information that is used in decision-making. As described in the guidelines, one would check the news before making buy/sell decisions
#This basic example is for short-/long-term and medium-/high-risk trades
def run_basic_backtest(df, path, tsymbol, term, risk_appetite, max_cash):

    mtdpy, mtd5y = gut.get_min_trading_days()

    #Create a data frame to save the stats and useful info to measure the performance of the strategy
    df_transactions = pd.DataFrame(columns=gut.get_trading_bt_columns(), index=range(mtd5y))

    history_len = len(df)

    total_shares = 0
    total_cost = 0
    total_cash = 0
    remaining_cash = max_cash
    avg_price = 0
    transactions_count = 0
    days_held = 0
    num_years = 0
    profit = 0
    profit_pct = 0
    buy_q = 0
    marked_for_buy = False
    marked_for_sell = False
    buy_now = False
    sell_now = False
    buy_block_num = 0
    cycle = ''
    note = ''
    sp500_comp_string = ''
    sci_note = ''
    pp_note = ''
    ever_ran_out_of_cash = False

    cash_mgmt_note = ''
    success_note = 'Strategy worked historically (approx. last 5 years)'
    failure_note = 'Strategy did NOT always work historically (approx. last 5 years)'
    result_note = success_note

    #Instantiate GUTILS class
    gutils = gut.GUTILS()

    last_buy_5y_price_ratio = 0

    #Numpy arrays for fast element access in the loop
    sh_gscores_na = df.SH_gScore.to_numpy()
    closing_prices_na = df.Close.to_numpy()
    tpc5y_na = df.TPC5Y.to_numpy()
    local_sr_na = df.LSR.to_numpy()
    cecs_na = df.CECS.to_numpy()

    for i in range(2, history_len):
        curr_sh_gscore = sh_gscores_na[i]
        prev_closing_price = closing_prices_na[i-1]
        curr_closing_price = closing_prices_na[i]
        curr_tpc5y = tpc5y_na[i]
        curr_local_sr = local_sr_na[i]
        curr_cecs = cecs_na[i]

        #Use this ratio to compare
        curr_5y_price_ratio = (curr_tpc5y/curr_closing_price)

        #Look for discount zone entry or if it is still in the "buy zone"
        if (((curr_sh_gscore >= MIN_SH_DISCOUNT_LEVEL) or (marked_for_buy and (curr_sh_gscore >= NEUTRAL_SH_LEVEL)))):

            marked_for_sell = False
            marked_for_buy = True
            buy_now = False

            #Check if rising for at least a day
            single_day_rising = (curr_closing_price > prev_closing_price)

            #Check if rising for two concecutive days
            consec_two_days_rising = (single_day_rising and (prev_closing_price > closing_prices_na[i-2]))

            # For brevity, we only want to buy when price is in the "buy zone" and  below our current average price
            if (total_shares and (curr_closing_price > avg_price)):
                buy_now = False
            elif (single_day_rising):
                if (risk_appetite == 'high'):
                    #higher trading risk so relaxed condition for buy when in "buy zone"
                    buy_now = True
                elif (consec_two_days_rising):
                    buy_now = True

            if (buy_now):
                if (curr_cecs >= 0.5):
                    #Buy quantity is managed better when news analysis is done
                    #This is a conservative approach in the absence of that
                    if (remaining_cash >= curr_closing_price):
                        if (total_shares):
                            buy_q = min(gut.get_nth_fib(buy_block_num), remaining_cash//curr_closing_price)
                            buy_block_num += 1
                        else:
                            #First buy is fib(1), so next buy uses fib(2)
                            buy_q = 1
                            buy_block_num = 2

                        #Update remaining cash
                        remaining_cash -= (buy_q*curr_closing_price)
                    else:
                        buy_q = 0
                        ever_ran_out_of_cash = True
                        result_note = failure_note

            if (buy_q):
                #Save this for comparison during sell-side check
                last_buy_5y_price_ratio = curr_5y_price_ratio

                #Mimic a buy order
                total_shares += buy_q
                total_cost += (curr_closing_price*buy_q)
                df_transactions.loc[transactions_count, "Date"] = df.Date[i].split(' ')[0]
                df_transactions.loc[transactions_count, "Price"] = round(curr_closing_price, 3)
                df_transactions.loc[transactions_count, "Action"] = 'BUY'
                df_transactions.loc[transactions_count, "Quantity"] = buy_q
                avg_price = total_cost/total_shares
                df_transactions.loc[transactions_count, "Avg_Price"] = round(avg_price, 3)
                transactions_count += 1
                buy_q = 0
        else:
            marked_for_buy = False
            buy_now = False
            buy_block_num = 1


        if (total_shares):
            #Check ongoing return
            total_cash = (total_shares * curr_closing_price)
            profit = (total_cash - total_cost)
            profit_pct = round(((profit*100)/total_cost), 3)

        #Check if price has fallen for one day
        single_day_falling = (curr_closing_price < prev_closing_price)

        #Check if price has fallen for two consecutive days
        consec_two_days_falling = (single_day_falling and (prev_closing_price < closing_prices_na[i-2]))

        #Check for premium level
        if (((curr_sh_gscore <= MIN_SH_PREMIUM_LEVEL) and total_shares) or marked_for_sell):
            marked_for_buy = False
            marked_for_sell = True
            sell_now = False
            #Check if in profit
            if (total_cost < total_cash):
                #Check if falling after a multi-day run or fallen for two consecutive days
                if (consec_two_days_falling):
                    if (term == 'short_term'):
                        if (risk_appetite == 'high'):
                            sell_now = True
                        else:
                            #For short-term: just sell if flat or -ve slope for support line or OLS shows downward trend
                            if (curr_local_sr <= -0.5):
                                sell_now = True
                    elif (term == 'long_term'):
                        #For long-term, we need more checks if risk_appetite is not high
                        if ((curr_local_sr <= -0.5) or (curr_cecs <= -0.5) or (risk_appetite == 'high')): #Check not too much room to rise
                            #If we already doubled then just sell irrespective of holding period
                            if (profit_pct > 100):
                                sell_now = True
                            elif ((curr_5y_price_ratio < 2) and (curr_5y_price_ratio < last_buy_5y_price_ratio)):
                                #If it doesn't seem to be doubling in 5 years and if our buy-time 5y price ratio is higher than current 5y price ratio then sell
                                sell_now = True
                            else:
                                #If it is < 5% then it is perhaps not going very far
                                if (profit_pct < 5):
                                    sell_now = True
                                else:
                                    #Check approx. number of years we've been holding
                                    num_years = days_held/mtdpy
                                    # we tend to give it at least 3 years to perform
                                    if (num_years >= 3):
                                        # If it is not showing at least 20% return per year then sell
                                        if (profit_pct < (num_years*20)):
                                            sell_now = True

                if (sell_now):
                    #Mimic a sell order
                    df_transactions.loc[transactions_count, "Date"] = df.Date[i].split(' ')[0]
                    df_transactions.loc[transactions_count, "Price"] = round(curr_closing_price, 3)
                    df_transactions.loc[transactions_count, "Action"] = 'SELL'
                    df_transactions.loc[transactions_count, "Quantity"] = total_shares
                    df_transactions.loc[transactions_count, "Avg_Price"] = round(avg_price, 3)
                    df_transactions.loc[transactions_count, "Profit"] = round(profit, 3)
                    df_transactions.loc[transactions_count, "Days_Held"] = days_held

                    #profit percentage
                    df_transactions.loc[transactions_count, "Return_Pct"] = profit_pct

                    #Get actual return for S&P500 for the same duration
                    start_date = df.Date[i-days_held].split(' ')[0]
                    end_date = df.Date[i].split(' ')[0]
                    actual_sp500_return = gutils.get_sp500_actual_return(start_date, end_date)

                    #Compare this return vs benchmark return side-by-side for same duration
                    df_transactions.loc[transactions_count, "SP500_Pct"] = actual_sp500_return
                    transactions_count += 1
                    total_shares = 0
                    total_cost = 0
                    days_held = 0
                    avg_price = 0
                    profit = 0
                    total_cash = 0
                    remaining_cash = max_cash
                    result_note = success_note
                    marked_for_sell = 0
                    sell_now = False
                    sp500_comp_string = ''
        else:
            marked_for_sell = False

        if (total_shares):
            days_held += 1


    #Add note for current info as it shows current environment is deemed +ve or -ve
    df_sci = pd.read_csv(path / f'{tsymbol}_gscores.csv', index_col='Unnamed: 0')
    if (df_sci.SCI_gScore[0] <= 0):
        sci_note = f'Current_info_data_overall_negative'
    else:
        sci_note = f'Current_info_data_overall_positive'

    #Show last closing price for convenience
    df_transactions.loc[transactions_count, "Last_Price"] = round(curr_closing_price, 3)

    #Check current stage (buy/sell/hold cycle) of our strategy execution
    if (marked_for_buy):
        cycle = 'Buy_cycle'
    elif (marked_for_sell):
        cycle = 'Sell_cycle'
    else:
        cycle = 'Hold_cycle'

    if (total_shares):
        df_transactions.loc[transactions_count, "Days_Held"] = days_held
        df_transactions.loc[transactions_count, "Return_Pct"] = profit_pct

    try:
        #Get projected price
        pp_ds = pd.read_csv(path / f'{tsymbol}_pp.csv')
        #Extract 3m, 1y, 5y to log in backtesting results
        pp_3m = round(pp_ds.middle_quantile[60], 3)
        pp_1y = round(pp_ds.middle_quantile[mtdpy], 3)
        pp_5yr = round(pp_ds.middle_quantile[len(pp_ds)-1], 3)
        pp_note = f'price projection[3m, 1y, 5yr]: {pp_3m}, {pp_1y}, {pp_5yr}'
    except:
        pp_note = f'Price projection tool has not been run for {tsymbol}'


    if (ever_ran_out_of_cash):
        cash_mgmt_note = ',Ran out of cash sometime'

    strategy_note = result_note + cash_mgmt_note

    #Update notes that can be used for better decision making
    #i.e Current info, price projection summary and if this strategy has worked historically or not
    note = f'{sci_note},{pp_note},{strategy_note}'
    df_transactions.loc[transactions_count, "Stage"] = cycle
    df_transactions.loc[transactions_count, "Notes"] = note
    df_transactions = df_transactions.truncate(after=transactions_count)

    #Save for later reference
    df_transactions.to_csv(path / f'{tsymbol}_gtrades_stats_{term}_{risk_appetite}_risk_appetite.csv')



#Terms and risk appetites the basic strategy is backtested for (the summary of today's actions reads all of them)
BACKTEST_TERMS = ('short_term', 'long_term')
BACKTEST_RISK_APPETITES = ('medium', 'high')

#Cash available to the strategy for each backtest
BACKTEST_MAX_CASH = 10000

class Backtester:
    """
    Base class for backtesting strategies. See module comments for requirements.
    """

    #Name of the backtesting strategy
    name = 'basic'

    def get_name(self):
        return self.name or type(self).__name__

    def backtest(self, df, path, tsymbol):
        """
        Backtest the strategy on the stock and save the results (see module comments).

        df: micro-gScores history (approx. last 5 years; <ticker>_micro_gscores.csv, checked against the price history)
        path: stock's data directory (tickers/<ticker>)
        tsymbol: ticker symbol

        Default: the basic strategy (run_basic_backtest()) for each term and risk appetite.
        """
        for risk_appetite in BACKTEST_RISK_APPETITES:
            for term in BACKTEST_TERMS:
                run_basic_backtest(df, path, tsymbol, term, risk_appetite, BACKTEST_MAX_CASH)


def get_default_backtester():
    return Backtester()


class GBT:
    def __init__(self, backtester=None):
        #backtester: Backtester instance (default: get_default_backtester())
        self.backtester = backtester if (backtester is not None) else get_default_backtester()

    def run_backtest(self, tsymbol):

        mtdpy, mtd5y = gut.get_min_trading_days()
        tickers_dir = gut.get_tickers_dir()

        try:
            path = tickers_dir / f'{tsymbol}'

            #Verify that prepared data corresponds to correct timeline and values before backtesting

            #We only need last 5y data
            df_orig = pd.read_csv(path / f'{tsymbol}_history.csv', usecols=['Date', 'Close'])
            df_len = len(df_orig)
            start_index = (df_len - mtd5y)
            if (start_index < 0):
                raise ValueError('Not enough stock history')
            end_index = df_len
            df = df_orig.copy()
            df.iloc[0:mtd5y] = df_orig.iloc[start_index:end_index]
            df = df.truncate(after=mtd5y-1)

            #Read the prepared data (gscores history and closing price) into dataframe
            df_gscores_history = pd.read_csv(path / f'{tsymbol}_micro_gscores.csv', index_col='Unnamed: 0')

            #Just double check data is consistent before backtesting
            #Numpy arrays for fast element access in the loop
            gscores_dates_na = df_gscores_history.Date.to_numpy()
            gscores_closing_prices_na = df_gscores_history.Close.to_numpy()
            dates_na = df.Date.to_numpy()
            closing_prices_na = df.Close.to_numpy()
            for i in range(len(df)):
                if (gscores_dates_na[i] != dates_na[i].split(' ')[0]):
                    print(f'{tsymbol}: gScores and Price history date mismatched at index {i}')
                    raise ValueError('gScores and price history date mismatched')

                diff_abs = round(abs(gscores_closing_prices_na[i] - closing_prices_na[i]), 3)
                if (diff_abs > 0.001):
                    print(f'{tsymbol}: gScores and Price history closing price mimatch at index: {i}')
                    print(f'{tsymbol}: Suggest deleting tickers dir and rerun the toolset starting with the scraper')
                    raise ValueError('gScores and price history closing price mismatched')

        except:
            print('\nERROR: Backtesting data initialization failed for symbol ', tsymbol)
            return

        #Run the backtesting strategy (plug-in; see Backtester)
        self.backtester.backtest(df_gscores_history, path, tsymbol)
