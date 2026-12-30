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
import numpy as np

#Estimate support and resistance lines
#
#Support and resistance are solved by the same code: resistance on close prices is
#support on negated close prices (highs become lows, '>' becomes '<'). Negation is exact
#in floating point, so the results are identical to separate support/resistance code.

WEEKLY_TRADING_DAYS = 5

#Prices and line values closer than this (relative to price) are the same; the difference is only rounding noise.
#Without it, whether a line that ends at the last price is below that price would be random
PRICE_TOLERANCE = 1e-9

#Get weekly low pivot indices (in chronological order). Pass negated prices for weekly highs.
def get_weekly_low_indices(prices):
    i = (len(prices)-1)
    curr_lowest = None
    curr_lowest_val_index = i
    prev_lowest_val_index = -1
    weekly_low_indices = []
    while (i >= 0):
        price = prices[i]
        if ((curr_lowest is None) or (curr_lowest > price)):
            curr_lowest = price
            curr_lowest_val_index = i

        if (not (i % WEEKLY_TRADING_DAYS)):
            while ((i > 0) and (curr_lowest > prices[i-1])):
                i -= 1
                curr_lowest = prices[i]
                curr_lowest_val_index = i

            if (prev_lowest_val_index != curr_lowest_val_index): #pragma: no branch (always, as each week's low is before the previous one)
                weekly_low_indices.append(curr_lowest_val_index)
                prev_lowest_val_index = curr_lowest_val_index
                curr_lowest = None

        i -= 1

    return weekly_low_indices[::-1]

#Walk back from start_index (down to bound_index) to the first local low. Returns bound_index if none.
def get_closer_low_index(prices, start_index, bound_index):
    j = start_index
    val = prices[j]
    while (j > bound_index):
        if (prices[j-1] < val):
            while ((j > bound_index) and (prices[j-1] < val)):
                j -= 1
                val = prices[j]
            return j
        j -= 1

    return bound_index

#Use the line between lp1 and lp2 only if no price after lp1 (other than lp2) crosses below it.
#Otherwise fall back to a flat line at lp2.
def draw_correct_support_line(prices_arr, lp1_index, lp2_index):
    lp1 = prices_arr[lp1_index]
    lp2 = prices_arr[lp2_index]

    if (lp1_index == lp2_index):
        support_line_slope = 0
    else:
        support_line_slope = (lp2 - lp1)/(lp2_index - lp1_index)

    support_line_c = (lp2 - (support_line_slope*lp2_index))

    #Check all points in (lp1_index, last index] except lp2_index itself
    x = np.arange(lp1_index+1, len(prices_arr))
    tolerance = (PRICE_TOLERANCE*abs(lp2))
    crossed = (prices_arr[lp1_index+1:] < ((support_line_slope*x) + support_line_c - tolerance))
    crossed[lp2_index-lp1_index-1] = False
    if (crossed.any()):
        return lp2_index, lp2_index, 0, lp2

    return lp1_index, lp2_index, support_line_slope, support_line_c

#Compute support line (start index, slope, intercept, at_all_time_low) on prices.
#at_all_time_low is True when no earlier price is below the last price.
#refine_only_if_below: Only look for closer lp1/lp2 points when they are already below last price
#(historically done for resistance but not for support; kept as-is to preserve behavior)
def get_support_line(prices, prices_arr, refine_only_if_below):
    last_index = (len(prices)-1)
    lcp = prices[last_index]
    tolerance = (PRICE_TOLERANCE*abs(lcp))

    #Get lows for each week
    low_indices = get_weekly_low_indices(prices)

    support_line_slope = 0
    lp1 = lp2 = lcp
    lp2_index = low_indices[0]
    diff_2p = 0
    start_point = low_indices[0]
    start_value = prices[start_point]
    found_valid_line = False

    for i in range((len(low_indices)-1), 0, -1):
        lp2_index = orig_lp2_index = low_indices[i]
        lp2 = prices[lp2_index]
        lp1_index = orig_lp1_index = low_indices[i-1]
        lp1 = prices[lp1_index]

        #Calculate slope for line connecting lp1 and lp2
        if (lp1_index == lp2_index): #pragma: no cover (can't happen: the weekly lows are different days)
            support_line_slope = 0
        else:
            support_line_slope = (lp2 - lp1)/(lp2_index - lp1_index)

        #Calculate the intercept
        support_line_c = (lp2 - (support_line_slope*lp2_index))

        #project y-value for last x-value
        lp = ((support_line_slope*last_index) + support_line_c)

        #Check if this is a relevant line between lp1 to lp2
        if (support_line_slope and ((lcp - lp) > tolerance)):
            #Relevant line. Check if interim points are all above line points
            lp1_index, lp2_index, support_line_slope, support_line_c = draw_correct_support_line(prices_arr, lp1_index, lp2_index)
            lp2 = prices[lp2_index]
            lp1 = prices[lp1_index]
            lp = ((support_line_slope*last_index) + support_line_c)

        diff_2p = (lcp - lp)

        if ((lcp - lp) > tolerance): #Valid line found
            found_valid_line = True
            #Use lp1 to lp2 line (by default)
            start_point = lp1_index
            start_value = lp1
            #Check if we should use (closer) lp2 instead
            if ((lcp > lp2) and ((lcp - lp2) <= diff_2p)):
                support_line_slope = 0
                lp2_index = get_closer_low_index(prices, last_index, lp2_index)
                start_point = lp2_index
                start_value = prices[lp2_index]
            break

        #Check if lp1 or lp2 qualify for a flat line
        support_line_slope = 0
        lp2_index = orig_lp2_index
        lp2 = prices[lp2_index]
        lp1_index = orig_lp1_index
        lp1 = prices[lp1_index]

        #Find a closer lp2
        if ((not refine_only_if_below) or (lp2 < lcp)):
            lp2_index = get_closer_low_index(prices, last_index, lp2_index)
            if (lp2_index != orig_lp2_index):
                lp2 = prices[lp2_index]
                lp1_index = orig_lp2_index
                lp1 = prices[lp1_index]

        #Find a closer lp1
        if ((not refine_only_if_below) or (lp1 < lcp)):
            lp1_index = get_closer_low_index(prices, lp2_index, lp1_index)
            if (lp1_index != orig_lp1_index):
                lp1 = prices[lp1_index]

        if (lcp > lp2):
            found_valid_line = True
            #Choose between lp2 and lp1 (whichever is closer to last price)
            if ((lcp > lp1) and not ((lcp - lp2) < (lcp - lp1))): #pragma: no cover (not seen: such a line would have been valid above)
                start_point = lp1_index
                start_value = lp1
            else:
                start_point = lp2_index
                start_value = lp2
            break
        elif (lcp > lp1):
            found_valid_line = True
            start_point = lp1_index
            start_value = lp1
            break
        #Valid line not found, try previous pair

    at_all_time_low = False
    if (not found_valid_line):
        support_line_slope = 0
        if (start_value >= lcp):
            #All-time low (no earlier price below last price): flat support at last price
            at_all_time_low = True
            start_point = last_index
            start_value = lcp

    #If this is a slant line, check if it is "too" far from last price
    if (support_line_slope and (lcp < lp1) and (lcp < lp2)):
        #Check if there is a better flat line. Start checking from lp2
        i = lp2_index
        while (i >= 0):
            #We want the val to be less than last price
            if (prices[i] < lcp):
                while ((i >= 1) and (prices[i-1] < prices[i])):
                    i -= 1
                if (diff_2p > (lcp - prices[i])):
                    #Our line is farther so pick this point for flat line
                    support_line_slope = 0
                    start_value = prices[i]
                    start_point = i
                break
            i -= 1

    #Calculate intercept based on which points we picked
    support_line_c = (start_value - (support_line_slope*start_point))

    return start_point, support_line_slope, support_line_c, at_all_time_low

#Line points for charting (NaN before the start point)
def get_line_series(df_len, start_point, slope, c):
    y_series = np.full(df_len, np.nan)
    x = np.arange(start_point, df_len)
    y_series[start_point:] = ((slope*x) + c)
    return y_series

#Plot charts
def draw_trend_charts(tsymbol, path, df, sr_data, y_support_series, y_resistance_series):
    #Import matplotlib only when charts are needed (unnecessarily expensive to import in each process when not needed)
    from matplotlib import pyplot as plt

    close = df.Close.to_numpy()
    df_len = len(close)
    x_vals = np.arange(df_len)
    lcp = close[df_len-1]

    #Use own figure/axes (not pyplot's implicit current figure) so nothing leaks between charts
    fig, ax = plt.subplots(nrows=1, figsize=(14, 10))
    try:
        #Need different widths for support/resistance lines compared to prices line
        ax.plot(x_vals, close, lw=0.5, ls='-.', label=tsymbol)
        for y_series, color, label in ((y_support_series, 'g', 'Current Approx. Moving Support Line'), (y_resistance_series, 'r', 'Current Approx. Moving Resistance Line')):
            #At all-time high/low the line is only the last point, so mark it to make it visible
            if (np.isnan(y_series[:-1]).all()):
                ax.plot(x_vals, y_series, lw=1, c=color, label=label, marker='o', markevery=[df_len-1])
            else:
                ax.plot(x_vals, y_series, lw=1, c=color, label=label)

        ax.set_title('Current Approx. Moving Support and Resistance levels')
        ax.legend()

        #Annotation text offsets are in screen points so they stay readable regardless of price scale.
        #Using arrowprops to clarify which text corresponds to which point
        arrow_cfg = dict(arrowstyle="->")
        #Labels sit to the left of the last point (right-aligned) with small vertical offsets so they
        #stay inside the plot area (no overlap with the title at all-time highs)
        label_cfg = dict(textcoords='offset points', ha='right', va='center', arrowprops=arrow_cfg)
        ax.annotate(f'{sr_data["CR_Y"]}', xy=(sr_data["CR_X"], sr_data["CR_Y"]), xytext=(-40, 10), **label_cfg)
        ax.annotate(f'{round(lcp, 3)}', xy=((df_len-1), lcp), xytext=(-40, 0), **label_cfg)
        ax.annotate(f'{sr_data["CS_Y"]}', xy=(sr_data["CS_X"], sr_data["CS_Y"]), xytext=(-40, -10), **label_cfg)

        #Attach the logo to figure (if available)
        #Precise location seems to not work on some platforms so place it at default location
        logo_path = Path(__file__).resolve().parent / 'data' / 'logo.png'
        if (logo_path.is_file()):
            try:
                fig.figimage(plt.imread(logo_path))
            except (OSError, ValueError):
                pass

        #Save trend charts for later reference (Use PDF instead of png to save space)
        out_dir = Path(path)
        out_dir.mkdir(parents=True, exist_ok=True)
        fig.savefig(out_dir / f'{tsymbol}_tc.pdf', format='pdf')
    finally:
        plt.close(fig)


#Compute current estimated moving support and resistance level
def compute_support_and_resistance_levels(tsymbol, path, df, generate_charts=False):
    if ((df is None) or (len(df) == 0)):
        raise ValueError(f'Empty price history for {tsymbol}')

    close_arr = df.Close.to_numpy(dtype=np.float64)
    #Plain list element access is faster than numpy scalar access in python loops
    close = close_arr.tolist()
    df_len = len(close)
    last_index = (df_len-1)
    lcp = close[last_index]

    #Support line
    s_start, support_line_slope, support_line_c, at_all_time_low = get_support_line(close, close_arr, False)

    #Resistance line (support line on negated prices, then negated back)
    r_start, resistance_line_slope, resistance_line_c, _ = get_support_line([-x for x in close], -close_arr, True)
    resistance_line_slope = -resistance_line_slope
    resistance_line_c = -resistance_line_c

    current_support_level_y = ((support_line_slope*last_index) + support_line_c)
    current_resistance_level_y = ((resistance_line_slope*last_index) + resistance_line_c)

    if ((support_line_slope < 0) or (resistance_line_slope < 0)):
        local_sr_score = -1.0
    else:
        channel_width = (current_resistance_level_y - current_support_level_y)
        if (channel_width <= 0):
            #No range (e.g. flat or single price history)
            local_sr_score = 0
        elif (at_all_time_low):
            #Price is at all-time low (no support below): treat as free fall
            local_sr_score = -1.0
        else:
            local_curr_position = (lcp - current_support_level_y) / channel_width
            if (local_curr_position >= 0.5):
                if (local_curr_position > 0.75):
                    local_sr_score = -1.0
                else:
                    local_sr_score = -0.5
            else:
                if (local_curr_position < 0.25):
                    local_sr_score = 1.0
                else:
                    local_sr_score = 0.5

    #Support and resistance data for log and charts
    sr_data = {
        'CS_Y': round(current_support_level_y, 3),
        'PDSL': round(((lcp - current_support_level_y)*100)/current_support_level_y, 3) if current_support_level_y else 0,
        'SLS': round(support_line_slope, 3),
        'CS_X': last_index,
        'CR_Y': round(current_resistance_level_y, 3),
        'RLS': round(resistance_line_slope, 3),
        'PDRL': round(((current_resistance_level_y - lcp)*100)/current_resistance_level_y, 3) if current_resistance_level_y else 0,
        'CR_X': last_index,
    }

    if generate_charts:
        y_support_series = get_line_series(df_len, s_start, support_line_slope, support_line_c)
        y_resistance_series = get_line_series(df_len, r_start, resistance_line_slope, resistance_line_c)
        draw_trend_charts(tsymbol, path, df, sr_data, y_support_series, y_resistance_series)

    local_sr_max_score = 10
    local_sr_score = round(local_sr_score*10)
    local_sr_log = f'Local support and resistance ref score: {local_sr_score}/10\nCurrent Approx. Moving Support level: {sr_data["CS_Y"]},support_line_slope:{sr_data["SLS"]},pct_diff: {sr_data["PDSL"]}\nCurrent Approx. Moving Resistance level: {sr_data["CR_Y"]},resistance_line_slope:{sr_data["RLS"]},pct_diff:{sr_data["PDRL"]}'

    return local_sr_score, local_sr_max_score, local_sr_log
