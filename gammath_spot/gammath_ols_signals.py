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

import pandas as pd
import numpy as np
from pathlib import Path
try:
    from gammath_spot import gammath_utils as gut
except:
    import gammath_utils as gut
from functools import lru_cache

#DISABLED (unused): to use it again, remove one leading # from each line of this block
#def local_add_constant(x):
#    """Removing dependence on statsmodels API"""
#    #Need first column with all 1s
#    return np.column_stack([np.ones(len(x)), x])

#cache and reuse same length arrays (help during backtesting; 1y and 5y are used for each day)
@lru_cache(maxsize=4)
def centered_x_and_sq_d_sum(n):
    """(x-mean_x) and sum of squares for x=0 to (n-1) """
    x_centered = np.arange(n, dtype=float) - (n-1) / 2.0
    x_centered.flags.writeable = False #No overwrites

    #sum of squared deviation
    return x_centered, (n*((n*n)-1)) / 12.0

class local_OLS:
    """Removing dependence on statsmodels API"""
    def __init__(self, y):
        #Convert X and Y to array
        self.y = y
        self.n = len(y)

    def fit(self):
        #Get the least squares solution using closed form [better for backtesting loop]
        y, n = self.y, self.n

        #Flat prices (e.g. halted/illiquid stock) have no variance so R2 is undefined (0/0).
        #Check min/max instead of sum_sq_total as rounding in mean can make that tiny non-zero
        if (y.min() == y.max()):
            self.params = np.array([y[0], 0.0])
            self.fittedvalues = np.full(n, y[0])
            self.resid = np.zeros(n)
            #Nothing to explain so don't treat it as a good fit
            self.rsquared = 0.0
            return self

        xc, ssd = centered_x_and_sq_d_sum(n)
        x_mean = (n-1)/2.0
        y_mean = y.mean()

        slope = np.dot(xc, y)/ssd
        intercept = y_mean - slope * x_mean
        self.params = np.array([intercept, slope])

        self.fittedvalues = intercept + slope * (xc + x_mean)
        self.resid = y - self.fittedvalues

        sum_sq_res = np.dot(self.resid, self.resid)
        yc = y - y_mean
        sum_sq_total = yc @ yc

        self.rsquared = 1.0 - (sum_sq_res / sum_sq_total)
        return self


def get_residual_stats(resid):
    #Current diff from the line and 25/50/75 percentile of diffs on the same side of the line
    if (resid[-1] <= 0):
        diffs = -resid[resid <= 0]
    else:
        diffs = resid[resid > 0]

    return abs(resid[-1]), gut.get_quartiles(diffs)

def get_ols_signals(tsymbol, df, path):

    mtdpy, mtd5y = gut.get_min_trading_days()

    ols_gscore = 0
    ols_max_score = 0
    ols_signals = ''
    curr_diff_sign = ''
    curr_diff_quantile_str = 'quantile ignored'
    slope_sign_5y = ''
    slope_sign_1y = ''

    #Get the price data for y-axis
    prices_len = len(df.Close)

    #We want at least 5 years of price history for generating 5Y LS line slope
    #OLS line slope is critical to conclude if dollar cost averaging strategy should be used
    if (prices_len < mtd5y):
        raise ValueError('price history too short')

    #use to_numpy instead of np.array to avoid unnecessary memcpy
    y_vals = df.Close.to_numpy(dtype=float)

    #OLS using local method

    #Model last 1 year data
    index_1y = mtdpy

    model_1y = local_OLS(y_vals[-index_1y:]).fit()

    #Model last 5 years data
    model = local_OLS(y_vals).fit()

    #Get yprediction to plot the 5y OLS line along with price chart
    y_predictions = model.fittedvalues

    if ((len(y_predictions) != prices_len) or (len(model.resid) != prices_len)):
        raise RuntimeError('Price data and prediction data length mismatched')

    #1Y predictions to plot along with the price chart. Will need all elements in same size so need to fill in nan elsewhere
    y1_predictions = np.full(prices_len, np.nan)
    y1_predictions[-index_1y:] = model_1y.fittedvalues

    #Get the R2 value for determining goodness-of-fit for 1y OLS
    fit_score_1y = round(model_1y.rsquared, 3)

    #Log the 1y score for debugging

    #Get the R2 value for determining goodness-of-fit for 5y OLS
    fit_score_5y = round(model.rsquared, 3)

    #Log the score for debugging

    #Slope of 1Y OLS line (just need to do y2-y1 to get the direction)
    slope_dir_1y = model_1y.params[1];
    if (slope_dir_1y < 0):
        slope_sign_1y = '-ve'
    else:
        slope_sign_1y = '+ve'

    #Slope of OLS line
    slope_dir_5y = model.params[1];
    if (slope_dir_5y < 0):
        slope_sign_5y = '-ve'
    else:
        slope_sign_5y = '+ve'

    #Last residuals
    residual_1y = model_1y.resid[-1]
    residual_5y = model.resid[-1]

    #Get percentile values of residuals on the same side of the line as the last one
    curr_1y_diff, (bp_1y, mp_1y, tp_1y) = get_residual_stats(model_1y.resid)
    curr_5y_diff, (bp_5y, mp_5y, tp_5y) = get_residual_stats(model.resid)

    #Best fit-score is 1; Using 0.9-1.0 as good fit (5y or 1y)
    fits_1y = ((fit_score_1y <= 1) and (fit_score_1y >= 0.9))
    fits_5y = ((fit_score_5y <= 1) and (fit_score_5y >= 0.9))

    #First establish which residual, diff and percentile values we will use based on fitness

    #5y residual is preferred as that is based on larger sample
    if (fits_5y):
        residual = residual_5y
        curr_diff = curr_5y_diff
        bp = bp_5y
        mp = mp_5y
        tp = tp_5y
        fit_score = fit_score_5y
    elif (fits_1y):
        residual = residual_1y
        curr_diff = curr_1y_diff
        bp = bp_1y
        mp = mp_1y
        tp = tp_1y
        fit_score = fit_score_1y
    else:
        residual = residual_5y
        curr_diff = curr_5y_diff
        bp = bp_5y
        mp = mp_5y
        tp = tp_5y
        fit_score = fit_score_5y

    if (slope_dir_1y <= 0):
        #Slope is -ve for last 1 year so no need to check fits or residuals
        ols_gscore -= 10
    else:
        #Finer scoring based on percentile only when there is a fit
        if (fits_5y or fits_1y):
            if (residual <= 0):
                #Below OLS line
                if (curr_diff < mp):
                    curr_diff_quantile_str = 'bottom half'

                if (curr_diff >= bp):
                    ols_gscore += 1

                    if (curr_diff >= mp):
                        ols_gscore += 2
                        curr_diff_quantile_str = 'middle quantile'

                    if (curr_diff >= tp):
                        ols_gscore += 2
                        curr_diff_quantile_str = 'top quantile'
            else:
                #Above OLS line
                if (curr_diff < mp):
                    curr_diff_quantile_str = 'bottom half'

                if (curr_diff >= bp):
                    ols_gscore -= 1

                    if (curr_diff >= mp):
                        ols_gscore -= 2
                        curr_diff_quantile_str = 'middle quantile'

                        if (curr_diff >= tp):
                            ols_gscore -= 2
                            curr_diff_quantile_str = 'top quantile'

        if (slope_dir_5y <= 0):
            #Slope is -ve for 5y but 1y is +ve so possible sign of recovery
            if (residual <= 0):
                #Below OLS line
                ols_gscore += 3
            else:
                #Above OLS line
                ols_gscore -= 3
        else:
            #Both slopes are +ve
            #Slope is -ve for 5y but 1y is +ve so possible sign of recovery
            if (residual <= 0):
                #Below OLS line
                ols_gscore += 5
            else:
                #Above OLS line
                ols_gscore -= 5


    ols_max_score += 10

    if (residual <= 0):
        curr_diff_sign = '-ve'
    else:
        curr_diff_sign = '+ve'

    #Return OLS lines data in a dataframe for plotting charts
    ols_df = pd.DataFrame({tsymbol: df.Close.to_numpy(), 'OLS': y_predictions, 'OLS_1Y': y1_predictions})

    ols_grec = f'ols_gscore:{ols_gscore}/{ols_max_score}'

    ols_signals = f'OLS: ols_fit_score:{fit_score},1y_slope:{slope_sign_1y},5y_slope:{slope_sign_5y},curr_diff:{curr_diff_sign},{curr_diff_quantile_str},{ols_grec}'

    #Set date as index for dataframe
    ols_df = ols_df.set_index(df.Date)

    return ols_df, ols_gscore, ols_max_score, ols_signals
