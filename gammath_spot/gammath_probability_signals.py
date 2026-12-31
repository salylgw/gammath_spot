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

try:
    from gammath_spot.gammath_pdp import get_price_dir_probability
    from gammath_spot.gammath_lgstic_signals import LgsticHistory, get_lgstic_signals, get_dates, LGSTIC_HISTORY_YEARS
except:
    from gammath_pdp import get_price_dir_probability
    from gammath_lgstic_signals import LgsticHistory, get_lgstic_signals, get_dates, LGSTIC_HISTORY_YEARS

ENOUGH_HISTORY_NOTE = 'ENOUGH_HISTORY'
NOT_ENOUGH_HISTORY_NOTE = 'NOT_ENOUGH_HISTORY_FOR_LONG_TERM_PROBABILITY'

#Max of probability score
PROBABILITY_MAX_SCORE = 10

PROBABILITY_COLUMNS = ('Date', 'Up_Probability', 'Probability_Score', 'Accuracy', 'Intervals', 'History_Years', 'Enough_History', 'Note')

def get_lt_history(df, lt_df):
    #Longer history for logistic regression, cut at the last date of df (no lookahead); df when not provided
    if (lt_df is None) or (len(lt_df) == 0):
        return df

    as_of = get_dates([df.Date.iloc[-1]]).iloc[0]
    known = (get_dates(lt_df.Date) <= as_of).to_numpy()

    return lt_df[known].reset_index(drop=True)

def get_probability_score(after_month_p):
    #Score (max PROBABILITY_MAX_SCORE) of UP probability after approx. a month
    if (after_month_p < 0.4):
        probability_score = -1.0
    elif (after_month_p < 0.5):
        probability_score = -0.5
    elif (after_month_p > 0.7):
        probability_score = 1.0
    elif (after_month_p > 0.6):
        probability_score = 0.5
    elif (after_month_p > 0.5):
        probability_score = 0.25
    else:
        probability_score = 0.0

    return round(probability_score*PROBABILITY_MAX_SCORE)

def get_up_probability(df, lt_df=None):
    #UP probability after approx. a month (without saving or logging anything)
    return round(LgsticHistory(get_lt_history(df, lt_df)).get_up_probability()[0], 3)

def get_probabilty_signals(tsymbol, df, path, lt_df=None):
    """
    Generate score based on empirical next day probability,
    and 1-month trend probability (weighted logistic regression over up to 20 years of lt_df history).
    Not enough (less than 20 years) history is noted and flagged.
    Saves results to <tsymbol>_probability.csv.
    """
    _, pdp_log = get_price_dir_probability(df)
    after_month_p, lgstic_log, lgstic_info = get_lgstic_signals(tsymbol, get_lt_history(df, lt_df), path)

    probability_score = get_probability_score(after_month_p)
    prob_max_score = PROBABILITY_MAX_SCORE
    prob_string = f'Probabilities score: {probability_score}/{prob_max_score}'
    probability_log = f'{prob_string}\n{pdp_log}\n{lgstic_log}'

    enough_history = lgstic_info['enough_history']
    if enough_history:
        note = ENOUGH_HISTORY_NOTE
    else:
        note = NOT_ENOUGH_HISTORY_NOTE
        probability_log = f'{probability_log}\nProbability Info: {NOT_ENOUGH_HISTORY_NOTE} (history: {lgstic_info["history_years"]} years; needs {LGSTIC_HISTORY_YEARS})'

    #Save probability and history flag for later reference
    prob_df = pd.DataFrame([{
        'Date': str(df.Date.iloc[-1]).split(' ')[0],
        'Up_Probability': after_month_p,
        'Probability_Score': probability_score,
        'Accuracy': lgstic_info['accuracy'],
        'Intervals': lgstic_info['intervals'],
        'History_Years': lgstic_info['history_years'],
        'Enough_History': enough_history,
        'Note': note,
    }], columns=PROBABILITY_COLUMNS)

    try:
        prob_df.to_csv(Path(path) / f'{tsymbol}_probability.csv', index=False)
    except OSError:
        print(f'\nERROR: saving probability data for {tsymbol}')

    return probability_score, prob_max_score, probability_log
