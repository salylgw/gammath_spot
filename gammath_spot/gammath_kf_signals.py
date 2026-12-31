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


#First days of a window aren't scored as state means of a history that starts there aren't at the desired values yet
KF_WARMUP_DAYS = 20

KER_LOOKBACK_DAYS = 14

def kf_state_means(observed_vals, transition_covariance=1.0, observation_covariance=1.0,
                   initial_state_mean = 0.0, initial_state_covariance=1.0, state=None, return_state=False):
    """Replace pykalman to use local single dimension KER-adaptive Kalman filter that returns filtered state means
    Just takes the 1-D Pandas series price inputs and returns 1-D np.ndarray of shape (n,) and the KER of the last price

    Can be used in two ways (values are exactly the same irrespective of how the history is divided between calls):
      - One-time: pass entire history without state
      - Stateful: use return_state=True to also get the state (last returned value) for the next call and
        pass it as state along with only the new days
    """
    z = np.asarray(observed_vals, dtype=float).ravel()
    n = z.size

    Q = float(transition_covariance)
    R_initial = float(observation_covariance)
    state_means = np.empty(n, dtype=float)

    if (state is None):
        state = {'x_est': None, 'p_est': None, 'ker': None}

    x_est = state['x_est']
    p_est = state['p_est']

    KER_factor, ker_state = gut.get_curr_ker(z, KER_LOOKBACK_DAYS, state=state['ker'], return_state=True)

    #KER is undefined for windows with a missing price: treat as noise. Otherwise, all the later state means will be undefined
    KER_factor[np.isnan(KER_factor)] = 0.0

    #Python floats are faster than numpy scalars in the loop
    for t, (price, ker) in enumerate(zip(z.tolist(), KER_factor.tolist())):
        if (x_est is None):
            #The very first day
            x_prediction = float(initial_state_mean)
            p_prediction = float(initial_state_covariance)
        else:
            #Predict step (best guess for new state is previous estimate. Uncertainty grows by Q)
            x_prediction = x_est
            p_prediction = p_est + Q

        #NaN is not equal to itself
        if (price != price):
            x_est, p_est = x_prediction, p_prediction
        else:
            #KER factor for observation noise (high KER means low noise and low KER means high noise)
            R = R_initial * (1.0 / (ker + 0.05))

            #Update step
            residual_innovation = price - x_prediction
            #residual variance = pred uncertainty + measurement noise
            s = p_prediction + R
            #Kalman gain (near 0 then trust the prediction; near 1 then trust the price)
            k = p_prediction / s
            x_est = x_prediction + k * residual_innovation
            p_est = (1.0-k) * p_prediction

        state_means[t] = x_est

    last_ker = float(KER_factor[-1]) if (n > 0) else 0.0

    if return_state:
        return state_means, last_ker, {'x_est': x_est, 'p_est': p_est, 'ker': ker_state}

    return state_means, last_ker

def get_quartile_points(value, quartiles, points):
    #Points and description based on where value falls in 25, 50, 75 percentile
    bp, mp, tp = quartiles
    total = 0
    quantile_str = ''

    if (value < mp):
        quantile_str = 'bottom half'

    if (value >= bp):
        total += points[0]

    if (value >= mp):
        total += points[1]
        quantile_str = 'middle quantile'

    if (value >= tp):
        total += points[2]
        quantile_str = 'top quantile'

    return total, quantile_str

def get_kf_state_means(tsymbol, df, state_means=None):
    #state_means: precomputed state means of df (see TIHistory in cgptgen_tilib); computed here when not provided

    if (len(df) == 0):
        raise ValueError('Incorrect length of data frame')

    #Get the state means based on closing prices
    if (state_means is None):
        state_means, curr_ker = kf_state_means(df.Close)
    else:
        #KER of the last day only needs the last few prices
        curr_ker = float(gut.get_curr_ker(df.Close.to_numpy(dtype=float)[-(KER_LOOKBACK_DAYS+1):], KER_LOOKBACK_DAYS)[-1])

    state_means = np.asarray(state_means, dtype=float)

    if (len(state_means) != len(df)):
        raise ValueError('Incorrect length of state means')

    #Use historical levels' comparison to current levels for computing buy/sell scores
    prices_na = df.Close.to_numpy(dtype=float)[KF_WARMUP_DAYS:]
    means_na = state_means[KF_WARMUP_DAYS:]

    #Missing prices are counted as above mean
    below_mean = (prices_na <= means_na)
    is_below = False
    curr_count = 0
    curr_diff = 0.0
    diffs = np.array([], dtype=float)
    counts = np.array([], dtype=float)

    if (len(prices_na) > 0):
        is_below = bool(below_mean[-1])

        #Historical diffs (including current) on the current side of the state mean
        all_diffs = np.abs(prices_na - means_na)
        curr_diff = float(all_diffs[-1])
        diffs = all_diffs[below_mean == is_below]
        diffs = diffs[~np.isnan(diffs)]

        #Lengths of consecutive days on the same side of the state mean (last one is the current one; sides alternate)
        crossings = np.flatnonzero(below_mean[1:] != below_mean[:-1]) + 1
        run_lengths = np.diff(np.concatenate(([0], crossings, [len(below_mean)])))
        curr_count = int(run_lengths[-1])
        counts = run_lengths[-3::-2] if (len(run_lengths) >= 3) else counts

    #bigger the difference could mean better price compared to mean
    diff_points, curr_diff_quantile_str = get_quartile_points(curr_diff, gut.get_quartiles(diffs), (2, 2, 3))
    count_points, curr_count_quantile_str = get_quartile_points(curr_count, gut.get_quartiles(counts), (1, 1, 1))

    #Below mean is a buy and above mean is a sell
    kf_gscore = (diff_points + count_points) if is_below else -(diff_points + count_points)
    kf_max_score = 10

    #Return KF state means in a dataframe for plotting charts
    kf_df = pd.DataFrame({tsymbol: df.Close.to_numpy(), 'KER-Adaptive Kalman Filter': state_means}, index=pd.Index(df.Date))

    kf_grec = f'kf_gscore:{kf_gscore}/{kf_max_score}'

    if is_below:
        kf_signals = f'KF:-ve_days:{curr_count_quantile_str},-ve_diff:{curr_diff_quantile_str},{kf_grec}'
    else:
        kf_signals = f'KF:+ve_days:{curr_count_quantile_str},+ve_diff:{curr_diff_quantile_str},{kf_grec}'

    return kf_df, kf_gscore, kf_max_score, kf_signals, curr_ker
