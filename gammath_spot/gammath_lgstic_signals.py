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
try:
    from gammath_spot import gammath_utils as gut
except:
    import gammath_utils as gut

#Approx. 1-month interval (trading days) for each regression sample
LGSTIC_INTERVAL_DAYS = 20

#Up to 20 years of history for regression; less than that is noted and flagged (not enough history)
LGSTIC_HISTORY_YEARS = 20

#Exponential decay of sample weights by age: newest weighs most, a year older weighs half
LGSTIC_HALF_LIFE_YEARS = 1.0

DAYS_PER_YEAR = 365.25

def sigmoid(logits):
    #Numerically stable: exponent is never positive so there is no overflow
    e = np.exp(-np.abs(logits))
    return np.where(logits >= 0, 1.0, e) / (1.0 + e)

def local_logistic_regression(x, y, sample_weights=None, max_iter=100, tol=1e-8):
    """Minimal (weighted) logistic trend and estimate next interval"""

    x = np.asarray(x, dtype=float).ravel()
    y = np.asarray(y, dtype=float).ravel()

    n = len(y)

    if n == 0:
        raise ValueError("No data for logistic regression")

    if not np.all((y == 0) | (y == 1)):
        raise ValueError("Only 0 and 1 allowed")

    #Equal weights unless specified
    w = np.ones(n) if sample_weights is None else np.asarray(sample_weights, dtype=float).ravel()

    if (len(w) != n) or np.any(w < 0) or (np.sum(w) <= 0):
        raise ValueError("Invalid sample weights")

    #Standardize time
    x_mean = np.mean(x)
    x_std = np.std(x)

    z = (x - x_mean) / x_std if x_std > 0 else np.zeros(n)
    next_z = (n - x_mean) / x_std if x_std > 0 else 0.0

    #one class only history
    if np.all(y == y[0]):
        next_p = (np.sum(w * y) + 0.5) / (np.sum(w) + 1)
        accuracy = 1.0
        return next_p, accuracy

    #Intercept (b0) and time slope (b1)
    b0, b1 = 0.0, 0.0
    logits = np.zeros(n)
    wy = w * y

    #L2 regularization on slope only
    def objective(logits, b1):
        return float(w @ np.logaddexp(0.0, logits) - wy @ logits) + 0.5 * b1 * b1

    curr_objective = objective(logits, b1)

    for _ in range(max_iter):
        #Numerically stable sigmoid
        p = sigmoid(logits)

        residuals = w * p - wy
        gradient_0 = float(residuals.sum())
        gradient_1 = float(residuals @ z) + b1

        #Hessian is a symmetric 2x2 matrix so its inverse is simple
        weights = w * p * (1.0 - p)
        weights_z = weights * z
        h00 = float(weights.sum()) + 1e-10
        h01 = float(weights_z.sum())
        h11 = float(weights_z @ z) + 1.0 + 1e-10
        determinant = h00 * h11 - h01 * h01

        step_0 = (h11 * gradient_0 - h01 * gradient_1) / determinant
        step_1 = (h00 * gradient_1 - h01 * gradient_0) / determinant

        #Backtracking ensures that each step does not increase the loss
        scale = 1.0
        while scale > 1e-8:
            candidate_0 = b0 - scale * step_0
            candidate_1 = b1 - scale * step_1
            candidate_logits = candidate_0 + candidate_1 * z
            candidate_objective = objective(candidate_logits, candidate_1)
            if candidate_objective <= curr_objective:
                break
            scale *= 0.5

        if scale <= 1e-8:
            break

        b0, b1, logits, curr_objective = candidate_0, candidate_1, candidate_logits, candidate_objective

        if scale * max(abs(step_0), abs(step_1)) < tol:
            break

    #(Weighted) in-sample accuracy, using a 0.5 classifiction threshold (probability >= 0.5 when logit >= 0)
    accuracy = round(float(w @ ((logits >= 0) == y)) / float(np.sum(w)), 3)

    #Estimate the next interval
    next_p = float(sigmoid(np.array([b0 + b1 * next_z]))[0])

    return next_p, accuracy

def get_dates(dates):
    #Date part ('YYYY-MM-DD') of price history dates (saved with time and UTC offset)
    return pd.to_datetime(pd.Series(dates).astype(str).str[:10], format='%Y-%m-%d').reset_index(drop=True)

def get_decay_weights(end_dates, as_of, half_life_years=LGSTIC_HALF_LIFE_YEARS):
    #Weight by calendar age of each sample (end date of interval): 1 at as_of, 0.5 a half-life earlier
    ages = np.datetime64(as_of, 'D') - np.asarray(end_dates).astype('datetime64[D]')
    age_years = ages.astype(float) / DAYS_PER_YEAR
    return np.power(0.5, age_years / half_life_years)

class LgsticHistory:
    """
    Price history for logistic regression as of any of its days. Dates are parsed only once, so
    use the same instance for all the days to be analyzed (e.g. historian).
    """

    def __init__(self, df):
        hist = df[['Date', 'Close']]
        known = hist.notna().all(axis=1).to_numpy()
        hist = hist[known]

        #Number of days with a price up to each day of df
        self.known_count = np.cumsum(known)
        self.closes = hist.Close.to_numpy(dtype=float)
        dates = pd.DatetimeIndex(get_dates(hist.Date))
        self.days = dates.to_numpy().astype('datetime64[D]')
        self.cutoff_days = (dates - pd.DateOffset(years=LGSTIC_HISTORY_YEARS)).to_numpy().astype('datetime64[D]')

    def get_up_probability(self, end_index=None):
        """
        UP probability after approx. a month (not rounded) and info (history_years, enough_history, intervals, accuracy) as of
        the day before end_index (default: last day). Nothing after that day is used.
        """
        end = len(self.closes)
        if (end_index is not None):
            end = int(self.known_count[end_index-1])

        if (end == 0):
            raise ValueError("No price history for logistic regression")

        as_of = self.days[end-1]
        cutoff = self.cutoff_days[end-1]

        #Last LGSTIC_HISTORY_YEARS. Enough history when there's price data at or before the cutoff
        start = int(np.searchsorted(self.days[:end], cutoff, side='right'))
        enough_history = (start > 0)
        history_years = round(int((as_of - self.days[start]).astype(int)) / DAYS_PER_YEAR, 2)

        #Get price sigmoid (approx. 1-month interval)
        closes = self.closes[start:end]
        y_vals_20d = gut.get_price_sigmoid(closes, LGSTIC_INTERVAL_DAYS).to_numpy(dtype=float)
        end_indices = gut.get_price_sigmoid_end_indices(len(closes), LGSTIC_INTERVAL_DAYS)

        if (len(y_vals_20d) == 0):
            raise ValueError("Not enough price history for logistic regression")

        #Newest interval weighs most
        sample_weights = get_decay_weights(self.days[start:end][end_indices], as_of)

        #Fit logistic trend
        next_20d_p, accuracy_score_20d = local_logistic_regression(np.arange(len(y_vals_20d), dtype=float), y_vals_20d, sample_weights)

        return next_20d_p, {
            'history_years': history_years,
            'enough_history': enough_history,
            'intervals': len(y_vals_20d),
            'accuracy': accuracy_score_20d,
        }

#Get UP/DOWN probabilities after approximately a month
def get_lgstic_signals(tsymbol, df, path):
    """
    Weighted (recent history weighs more) logistic trend of approx. 1-month price direction over up to
    LGSTIC_HISTORY_YEARS of df's history (df must end at the date being analyzed).
    Returns UP probability, log and info (history_years, enough_history, intervals, accuracy).
    """
    next_20d_p, lgstic_info = LgsticHistory(df).get_up_probability()
    a20dup = round(next_20d_p, 3)

    #Log output for quick reference
    lgstic_log = f'Probability after approx. a month: UP:{a20dup}, DOWN: {round((1-a20dup), 3)},accu_score:{lgstic_info["accuracy"]},history_years:{lgstic_info["history_years"]}/{LGSTIC_HISTORY_YEARS},half_life_years:{LGSTIC_HALF_LIFE_YEARS}'

    return a20dup, lgstic_log, lgstic_info
