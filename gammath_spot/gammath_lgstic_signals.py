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

def local_logistic_regression(x, y, sample_weights=None, max_iter=100, tol=1e-8):
    """Minimal (weighted) logistic trend and estimate next interval"""

    x = np.asarray(x, dtype=float).ravel()
    y = np.asarray(y, dtype=float).ravel()

    n = len(y)

    if n == 0:
        raise ValueError("No data for logistic regression")

    if not np.all(np.isin(y, [0, 1])):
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

    #Intercept and time slope
    X = np.column_stack((np.ones(n), z))
    beta = np.zeros(2)

    #L2 regularization on slope only
    penalty = np.diag([0.0, 1.0])

    def objective(b):
        logits = X @ b
        return (np.sum(w * (np.logaddexp(0.0, logits) - y * logits)) + 0.5 * b @ penalty @ b)

    for _ in range(max_iter):
        logits = X @ beta

        #Numerically stable sigmoid
        p = np.empty_like(logits)
        positive = logits >= 0
        p[positive] = 1.0 / (1.0 + np.exp(-logits[positive]))

        e = np.exp(logits[~positive])
        p[~positive] = e / (1.0 + e)

        gradient = X.T @ (w * (p - y)) + penalty @ beta
        weights = w * p * (1.0 - p)

        hessian = (X.T * weights) @ X + penalty
        hessian += np.eye(2) * 1e-10

        step = np.linalg.solve(hessian, gradient)
        old_objective = objective(beta)

        #Backtracking ensures that each step does not increase the loss
        scale = 1.0
        while scale > 1e-8:
            candidate = beta - scale * step
            if objective(candidate) <= old_objective:
                break
            scale *= 0.5

        if scale <= 1e-8:
            break

        beta = candidate

        if np.max(np.abs(scale * step)) < tol:
            break

    #(Weighted) in-sample accuracy, using a 0.5 classifiction threshold
    logits = X @ beta
    probabilities = 1.0 / (1.0 + np.exp(-np.clip(logits, -500, 500)))
    accuracy = round(np.sum(w * ((probabilities >= 0.5).astype(int) == y)) / np.sum(w), 3)

    #Estimate the next interval
    next_logit = beta[0] + beta[1] * next_z
    next_p = 1.0 / (1.0 + np.exp(-np.clip(next_logit, -500, 500)))

    return next_p, accuracy

def get_dates(dates):
    #Date part ('YYYY-MM-DD') of price history dates (saved with time and UTC offset)
    return pd.to_datetime(pd.Series(dates).astype(str).str[:10], format='%Y-%m-%d').reset_index(drop=True)

def get_decay_weights(end_dates, as_of, half_life_years=LGSTIC_HALF_LIFE_YEARS):
    #Weight by calendar age of each sample (end date of interval): 1 at as_of, 0.5 a half-life earlier
    age_years = (as_of - pd.Series(end_dates)).dt.days.to_numpy(dtype=float) / DAYS_PER_YEAR
    return np.power(0.5, age_years / half_life_years)

def get_lgstic_history(df):
    """
    Last LGSTIC_HISTORY_YEARS of df's prices (df must end at the date being analyzed; nothing after it is used).
    Returns dates, closes, years of history used and whether history covers LGSTIC_HISTORY_YEARS.
    """
    hist = df[['Date', 'Close']].dropna()

    if hist.empty:
        raise ValueError("No price history for logistic regression")

    dates = get_dates(hist.Date)
    closes = hist.Close.astype(float).reset_index(drop=True)
    as_of = dates.iloc[-1]

    cutoff = as_of - pd.DateOffset(years=LGSTIC_HISTORY_YEARS)

    #Enough history when there's price data at or before the cutoff
    enough_history = bool(dates.iloc[0] <= cutoff)

    in_window = (dates > cutoff)
    dates = dates[in_window].reset_index(drop=True)
    closes = closes[in_window].reset_index(drop=True)

    history_years = round((as_of - dates.iloc[0]).days / DAYS_PER_YEAR, 2)

    return dates, closes, history_years, enough_history

#Get UP/DOWN probabilities after approximately a month
def get_lgstic_signals(tsymbol, df, path):
    """
    Weighted (recent history weighs more) logistic trend of approx. 1-month price direction over up to
    LGSTIC_HISTORY_YEARS of df's history (df must end at the date being analyzed).
    Returns UP probability, log and info (history_years, enough_history, intervals, accuracy).
    """
    dates, prices, history_years, enough_history = get_lgstic_history(df)

    #Get price sigmoid (approx. 1-month interval)
    sigmoid_vals_20d = gut.get_price_sigmoid(prices, LGSTIC_INTERVAL_DAYS)
    end_indices = gut.get_price_sigmoid_end_indices(len(prices), LGSTIC_INTERVAL_DAYS)

    y_vals_20d = np.array(sigmoid_vals_20d).ravel()
    x_vals_20d = np.arange(len(y_vals_20d), dtype=float)

    if (len(y_vals_20d) == 0):
        raise ValueError("Not enough price history for logistic regression")

    #Newest interval weighs most
    sample_weights = get_decay_weights(dates.iloc[end_indices], dates.iloc[-1])

    #Fit logistic trend
    next_20d_p, accuracy_score_20d = local_logistic_regression(x_vals_20d, y_vals_20d, sample_weights)
    a20dup = round(next_20d_p, 3)

    #Log output for quick reference
    lgstic_log = f'Probability after approx. a month: UP:{a20dup}, DOWN: {round((1-a20dup), 3)},accu_score:{accuracy_score_20d},history_years:{history_years}/{LGSTIC_HISTORY_YEARS},half_life_years:{LGSTIC_HALF_LIFE_YEARS}'
    lgstic_info = {
        'history_years': history_years,
        'enough_history': enough_history,
        'intervals': len(y_vals_20d),
        'accuracy': accuracy_score_20d,
    }

    return a20dup, lgstic_log, lgstic_info
