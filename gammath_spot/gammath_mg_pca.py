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

#This is a work-in-progress and has some TBDs (e.g. integrate into RL).
#Do not use yet

#Use Principal Component Analysis to derive weights for micro-gScores and calculate overall gScore
#The weight is derived based on how strongly each micro-gScore moves together with other micro-gScores
#AND
#The weight is derived based on how stable is a micro-gScore
#Following code is simplified as weight is derived from summing, overall components so order doesn't matter
#Variance ratios stay paired with own loadings as that is guaranteed by PCA
#That sum over all components is same as (correlation matrix @ reference)/trace so there is no need to fit PCA.
#Running sums provide the correlation matrix for every day in one pass

from pathlib import Path
import pandas as pd
import numpy as np
try:
    from gammath_spot import gammath_utils as gut
except:
    import gammath_utils as gut

def get_pca_derived_gscores(df_micro_gscores_history):
    mtdpy, _ = gut.get_min_trading_days()

    micro_gscore_data = df_micro_gscores_history.to_numpy(dtype=float)
    time_steps = len(micro_gscore_data)

    pca_derived_overall_gscores = np.full(time_steps, np.nan)

    if (time_steps > mtdpy):
        if not np.isfinite(micro_gscore_data).all():
            raise ValueError('Micro-gScores history has missing or infinite values')

        #Row i of everything below uses data upto and including day i
        num_days = np.arange(1, time_steps+1)[:, None]

        #Offset from first day doesn't change the correlations and keeps constant micro-gScores at exact 0
        data = micro_gscore_data - micro_gscore_data[0]
        means = data.cumsum(axis=0) / num_days
        covariances = (data[:, :, None] * data[:, None, :]).cumsum(axis=0) / num_days[:, :, None]
        covariances -= means[:, :, None] * means[:, None, :]

        #Constant micro-gScores (so far) get a scale of 1. Their covariances are 0 so weight is 0
        constant = (np.maximum.accumulate(data, axis=0) == np.minimum.accumulate(data, axis=0))
        variances = np.diagonal(covariances, axis1=1, axis2=2)
        scales = np.sqrt(np.where(constant, 1.0, variances))

        #Correlation matrix @ reference where reference is 1 for all micro-gScores [1 means discounted and -1 means premium]
        #Trace is left out as weight size gets normalized below
        micro_gscore_weights = (covariances / (scales[:, :, None] * scales[:, None, :])).sum(axis=2)

        #convert to weights on uncentered micro-gScores
        weights = micro_gscore_weights / scales

        #Make weight size comparable across steps
        weight_sizes = np.abs(weights).sum(axis=1, keepdims=True)
        weights = np.divide(weights, weight_sizes, out=np.zeros_like(weights), where=(weight_sizes > 0))

        #Each day's score uses weights upto previous day [must not lookahead]; 0 is not centered in micro gScores so no centering
        gscores = (micro_gscore_data[mtdpy:] * weights[mtdpy-1:-1]).sum(axis=1)

        #Normalize PCA derived overall gscore (Maintain original scale of -1 to +1)
        max_abs_gscores_so_far = np.maximum.accumulate(np.abs(gscores))
        pca_derived_overall_gscores[mtdpy:] = np.divide(gscores, max_abs_gscores_so_far, out=np.zeros_like(gscores), where=(max_abs_gscores_so_far > 0))

    return pd.DataFrame({'Weighted_gScores': pca_derived_overall_gscores}, index=range(time_steps))
