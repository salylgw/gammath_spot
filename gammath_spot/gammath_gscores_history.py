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

from pathlib import Path
import pandas as pd
import os
import shutil

try:
    from gammath_spot import gammath_utils as gut
    from gammath_spot import gammath_data_state as gdst
    from gammath_spot import gammath_stocks_analysis as gsa
    from gammath_spot import gammath_mg_pca as gspca
    from gammath_spot.cgptgen_tilib import TIHistory
    from gammath_spot.gammath_lgstic_signals import LgsticHistory
except:
    import gammath_utils as gut
    import gammath_data_state as gdst
    import gammath_stocks_analysis as gsa
    import gammath_mg_pca as gspca
    from cgptgen_tilib import TIHistory
    from gammath_lgstic_signals import LgsticHistory

def get_missing_gscores_count(df, gscores):

    mtdpy, mtd5y = gut.get_min_trading_days()
    df_len = len(df)
    gscores_len = len(gscores)
    missing_gscores_count = -1

    #Get last gscore date to search
    last_gscore_date = gscores.Date[gscores_len-1]

    bottom = (df_len-mtd5y-1)
    top = (df_len - 1)

    #Assuming history is not run that often so there might be a gap of many days
    #Using binary search on that premise to get O(logn)
    #Otherwise sequential search O(n) starting from end would be better (if history is run every week)
    while (bottom <= top):
        middle = (bottom + top)//2
        #Get df date at mid-index
        df_date = df.Date[middle].split(' ')[0]
        if (last_gscore_date == df_date):
            missing_gscores_count = (df_len - 1 - middle)
            break
        else:
            if (last_gscore_date > df_date):
                bottom = (middle + 1)
            else:
                top = (middle - 1)

    return missing_gscores_count

class GSH:

    def get_gscores_history(self, tsymbol, generate_charts=False):

        Tickers_dir = gut.get_tickers_dir()
        path = Tickers_dir / f'{tsymbol}'

        mtdpy, mtd5y = gut.get_min_trading_days()

        try:
            #Read Stock summary info into DataFrame
            df = pd.read_csv(path / f'{tsymbol}_history.csv', usecols=['Date', 'High', 'Low', 'Close', 'Volume'])
            df_len = len(df)
            df_last_date = df.Date[df_len-1].split(' ')[0]

            initial_end_index = df_len - mtd5y + 1
            initial_start_index = initial_end_index - mtd5y

            if (initial_start_index < 0):
                print('\nInsufficient stock history for symbol ', tsymbol)
                raise ValueError('Insufficient stock history')

            #Price history changes recorded by the scraper (see gammath_data_state)
            data_state = gdst.read_state(path, tsymbol)
            data_epoch = data_state['history_epoch']
            fg_market = gdst.get_fg_market(data_state)
            #Fear gauge changes recorded by the scraper (fear gauge actually used; see gut.compute_broad_fg_gscore())
            used_fg_market = fg_market if gut.get_fear_gauge_file(fg_market).exists() else gut.DEFAULT_FG_MARKET
            fg_epoch = gdst.get_fg_epoch(gdst.read_fg_state(Tickers_dir), used_fg_market)
            gscores_action = gdst.gscores_action(data_state, fg_epoch)

            #Check if we have micro-gscores history for this stock
            micro_gscores_file = path / f'{tsymbol}_micro_gscores.csv'
            gscores_history_exists = micro_gscores_file.exists()

            if (gscores_history_exists):
                if (gscores_action == gdst.CHANGE_REBUILD):
                    #Saved micro-gScores are not consistent with the price history (e.g. data revision or data provider change)
                    #or were computed by an earlier version of gScores computation or with a different fear gauge
                    print(f'\n{tsymbol}: price history, gScores computation or fear gauge changed; recomputing entire gScores history')
                    gscores_history_exists = False
                else:
                    df_gscores = pd.read_csv(micro_gscores_file, index_col='Unnamed: 0')

                    if (gscores_action == gdst.CHANGE_RESCALE):
                        #Split/dividend: gScores don't depend on price scale so only price fields need to be rescaled
                        try:
                            df_gscores = gdst.rescale_gscores(df_gscores, df)
                        except ValueError as e:
                            print(f'\n{tsymbol}: {e}; recomputing entire gScores history')
                            gscores_history_exists = False

                if (not gscores_history_exists):
                    #Keep the previous micro-gScores for reference
                    shutil.copyfile(micro_gscores_file, path / f'{tsymbol}_micro_gscores_prev.csv')

            if (gscores_history_exists):
                gscores_len = len(df_gscores)
                gscores_last_date = df_gscores.Date[gscores_len-1]
                #Get the missing count for gScores history
                missing_gscores_count = get_missing_gscores_count(df, df_gscores)

                if (missing_gscores_count != -1):
                    #Add one to get last gScore again; Doing this to avoid mismatch if previous run was done before the closing price for the day was established
                    missing_gscores_count += 1
                    initial_end_index = (df_len - missing_gscores_count + 1)
                    initial_start_index = (initial_end_index - mtd5y)
                    #Clip missing_gscores_count-gscores from start to make room for missing gscores near the end. Also, we want to redo last one as noted above
                    df_gscores = df_gscores.truncate(after=gscores_len-2).truncate(before=missing_gscores_count-1).reset_index().drop(columns='index')
                else:
                    missing_gscores_count = mtd5y
            else:
                missing_gscores_count = mtd5y

            #Get the columns for micro-gScores
            interim_df_gscores = pd.DataFrame(columns=gut.get_sh_gscores_df_columns(), index=range(missing_gscores_count))

            #Create a GSA instance
            gsa_instance = gsa.GSA()

            #Compute RSI, MFI, Bollinger bands, MACD, slow stochastic and Kalman filter of each day once (instead of recomputing these for each window)
            ti_history = TIHistory()
            ti_history.append(df)

            #Logistic regression uses up to 20 years of history before each day (not limited to the 5Y window)
            lgstic_history = LgsticHistory(df)

            #Brute force (initial experiment; optimize later) for now to run through entire history
            for i in range(missing_gscores_count):
                #Use a different df starting index 0 (new df for each window keeps the numeric dtypes; copying into a preallocated empty df makes all columns object dtype, which is slower)
                df1 = df.iloc[initial_start_index+i:initial_end_index+i].reset_index(drop=True)
                indicators = ti_history.get_window_indicators(initial_start_index+i, initial_end_index+i)
                indicators['up_probability'] = round(lgstic_history.get_up_probability(initial_end_index+i)[0], 3)
                interim_df_gscores.iloc[i], signals = gsa_instance.do_stock_history_analysis(tsymbol, path, df1, need_signals_info=False, indicators=indicators)

            if (gscores_history_exists):
                df_gscores = pd.concat([df_gscores, interim_df_gscores], ignore_index=True)
            else:
                df_gscores = interim_df_gscores

            #Save gscores history
            gdst.save_csv(df_gscores, micro_gscores_file)

            #Saved micro-gScores are now consistent with the price history
            data_state = gdst.read_state(path, tsymbol)
            data_state['gscores_epoch'] = data_epoch
            data_state['gscores_version'] = gdst.GSCORES_VERSION
            data_state['gscores_fg_market'] = fg_market
            data_state['gscores_fg_epoch'] = fg_epoch
            gdst.write_state(path, tsymbol, data_state)

            pca_gscores_df = gspca.get_pca_derived_gscores(df_gscores[['Price', 'RSI', 'BBANDS', 'MACD', 'KF', 'OLS', 'MFI', 'Stoch', 'CECS', 'LSR']])
            gdst.save_csv(pca_gscores_df, path / f'{tsymbol}_weighted_gscores.csv')

            if generate_charts:
                #Import matplotlib only when charts are needed (avoid unnecessry import in each process)
                from matplotlib import pyplot as plt

                #Draw the charts (along with dates) to get a general idea of correlations
                _, axes = plt.subplots(nrows=12, figsize=(28, 47))

                logo_file_found = True

                try:
                    #Get the path of the program/package
                    pgm_dir_path, fn = os.path.split(__file__)

                    #Append the data dir
                    pgm_data_path = os.path.join(pgm_dir_path, 'data')

                    #Read the logo
                    logo_data = plt.imread(f'{pgm_data_path}/logo.png')
                except:
                    logo_file_found = False

                closing_prices_df = pd.DataFrame({tsymbol: df_gscores.Close[0:mtd5y]})
                closing_prices_df = closing_prices_df.set_index(df_gscores.Date[0:mtd5y])
                closing_prices_df.plot(ax=axes[0],lw=1,title='Stock history')
                sh_gscores_df = pd.DataFrame({'SH_gscores': df_gscores.SH_gScore[0:mtd5y], 'Weighted_gScore': pca_gscores_df.Weighted_gScores[0:mtd5y]})
                sh_gscores_df = sh_gscores_df.set_index(df_gscores.Date)
                sh_gscores_df.plot(ax=axes[1],lw=1,title='Stock History based gScores')
                axes[1].axhline(0.5,lw=1,ls='-',c='r')
                axes[1].axhline(0,lw=1,ls='-',c='r')
                axes[1].axhline(-0.5,lw=1,ls='-',c='r')
                price_gscores_df = pd.DataFrame({'Price-micro-gScores': df_gscores.Price[0:mtd5y]})
                price_gscores_df = price_gscores_df.set_index(df_gscores.Date)
                price_gscores_df.plot(ax=axes[2],lw=1,title='Price micro-gScores')
                rsi_gscores_df = pd.DataFrame({'RSI-micro-gScores': df_gscores.RSI[0:mtd5y]})
                rsi_gscores_df = rsi_gscores_df.set_index(df_gscores.Date)
                rsi_gscores_df.plot(ax=axes[3],lw=1,title='RSI micro-gScores')
                bbands_gscores_df = pd.DataFrame({'BBANDS-micro-gScores': df_gscores.BBANDS[0:mtd5y]})
                bbands_gscores_df = bbands_gscores_df.set_index(df_gscores.Date)
                bbands_gscores_df.plot(ax=axes[4],lw=1,title='BBANDS micro-gScores')
                macd_gscores_df = pd.DataFrame({'MACD-micro-gScores': df_gscores.MACD[0:mtd5y]})
                macd_gscores_df = macd_gscores_df.set_index(df_gscores.Date)
                macd_gscores_df.plot(ax=axes[5],lw=1,title='MACD micro-gScores')
                kf_gscores_df = pd.DataFrame({'KF-micro-gScores': df_gscores.KF[0:mtd5y]})
                kf_gscores_df = kf_gscores_df.set_index(df_gscores.Date)
                kf_gscores_df.plot(ax=axes[6],lw=1,title='KF micro-gScores')
                ols_gscores_df = pd.DataFrame({'OLS-micro-gScores': df_gscores.OLS[0:mtd5y]})
                ols_gscores_df = ols_gscores_df.set_index(df_gscores.Date)
                ols_gscores_df.plot(ax=axes[7],lw=1,title='OLS micro-gScores')
                mfi_gscores_df = pd.DataFrame({'MFI-micro-gScores': df_gscores.MFI[0:mtd5y]})
                mfi_gscores_df = mfi_gscores_df.set_index(df_gscores.Date)
                mfi_gscores_df.plot(ax=axes[8],lw=1,title='MFI micro-gScores')
                stoch_gscores_df = pd.DataFrame({'Stoch-micro-gScores': df_gscores.Stoch[0:mtd5y]})
                stoch_gscores_df = stoch_gscores_df.set_index(df_gscores.Date)
                stoch_gscores_df.plot(ax=axes[9],lw=1,title='Stoch micro-gScores')
                lsr_gscores_df = pd.DataFrame({'Local-Support-Resistance-micro-gScores': df_gscores.LSR[0:mtd5y]})
                lsr_gscores_df = lsr_gscores_df.set_index(df_gscores.Date)
                lsr_gscores_df.plot(ax=axes[10],lw=1,title='LSR micro-gScores')
                cecs_gscores_df = pd.DataFrame({'CECS-micro-gScores': df_gscores.CECS[0:mtd5y]})
                cecs_gscores_df = cecs_gscores_df.set_index(df_gscores.Date)
                cecs_gscores_df.plot(ax=axes[11],lw=1,title='CECS micro-gScores')

                if (logo_file_found):
                    #Attach the logo to figure
                    #Precise location seems to not work on some platforms so place it at default location
                    #Depending on the origin, it will be at lower or upper left corner
                    plt.figimage(logo_data)

                #Save figure for later reference
                #Use PDF instead of png to save space
                plt.savefig(path / f'{tsymbol}_gscores_charts.pdf', format='pdf')
                plt.close(fig=None)

            return df_gscores
        except:
            print('\nERROR: gScores history failed for symbol ', tsymbol)
            return pd.DataFrame()

    def save_gscores_history(self, tsymbol, generate_charts=False):
        self.get_gscores_history(tsymbol, generate_charts)
