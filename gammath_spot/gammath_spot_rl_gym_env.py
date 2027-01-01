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

import argparse
import json
import os
import sys
import time

#Gammath utils shuld be before numpy, pandas and tensorflow since it limits numerical libraries to one thread per process
try:
    from gammath_spot import gammath_utils as gut
except:
    import gammath_utils as gut


import pandas as pd
import numpy as np

#gymnasium and tensorflow are optional dependencies (only needed for the trading simulator)
try:
    import gymnasium as gym
    from gymnasium import spaces
    from gymnasium.envs.registration import register, registry

    #Tensorflow shows default messages depending on GPU that may not exist on the system
    #Need to disable those logs
    os.environ['TF_CPP_MIN_LOG_LEVEL'] = '3'
    import tensorflow as tf
    #Specifying input_shape in first layer is resulting in warning so using Input object to specify input shape explicitly
    from tensorflow.keras import Input
    from tensorflow.keras.models import Sequential, load_model
    from tensorflow.keras.layers import Dense
    from tensorflow.keras.optimizers import Adam
except ImportError as e:
    raise ImportError(f'The trading simulator is optional and has missing dependencies ({e.name}). '
                      'Install them with: pip install "gammath-spot[simulator]"') from e

#This is experimental and not for use yet. A larger history is needed to make it at par with backtesting
#Also, lot more testing is required
#Default values to cover broadest variety of stocks.
mtdpy, _ = gut.get_min_trading_days()
MIN_PREMIUM_LEVEL = -0.5
NEUTRAL_LEVEL = 0.0
MIN_DISCOUNT_LEVEL = 0.5
MAX_TRADING_DAYS = (mtdpy << 1)
MAX_DOLLARS_PER_STOCK = 10000
#Most recent ~1 year is held out for testing (out-of-sample); everything before it is used for training
TEST_TRADING_DAYS = mtdpy
MAX_TRAINING_EPISODES = 1000

#Default number of days ahead that the agent looks for profit (see SPOTSettings.horizon_days)
#Discount horizon in trading days (~3 months); effective horizon is 1/(1-GAMMA)
#Longer horizons (e.g. ~1 year) make DQN training less stable without additional stabilizers
GAMMA_HORIZON_DAYS = 63
GAMMA = 1 - (1/GAMMA_HORIZON_DAYS)   #~0.984

#Bump this when observation features, rules or network architecture change so saved models get retrained
RL_MODEL_VERSION = 2

#Trading profiles (similar to backtesting except the term because there isn't enough data to manage long term)
trading_profiles = ('medium_risk', 'high_risk')

#Micro gScores columns that aren't used as features. Probability is informational only
NON_FEATURE_COLUMNS = ['Date', 'Close', 'TPC5Y', 'Probability']

#Selling is allowed only at a profit, so a position may still be open at the end of a run
INCOMPLETE_NOTE = 'Sell not completed: no profitable sell signal by end of period (news/business conditions may not have allowed completion)'
#Fewer swings than this in gScores history makes swing timing statistics unreliable
MIN_RELIABLE_SWINGS = 3

class SPOTSettings:
    """
    What can be different in another version of the simulator, without changing this file: subclass, override what's different
    and pass an instance to run_simulator() (or main()). Without one, get_default_settings() is used.

    Instances must be picklable (tickers are trained in parallel, each in its own process started with spawn), so the
    subclass must be at module level and have only plain configuration as state.
    """

    #Models are saved with this name so that differently configured versions don't use each other's. Default has no name
    name = ''

    #Bump this in a subclass when its features, rules or rewards change so that saved models get retrained
    model_version = RL_MODEL_VERSION

    #Number of trading days ahead that the agent looks for profit: rewards further away than this count for little.
    #It's not a deadline by which the profit must be made. Saved models get retrained when this changes
    horizon_days = GAMMA_HORIZON_DAYS

    #Trading profiles to train and run
    trading_profiles = trading_profiles

    #Micro gScores columns that aren't used as features
    non_feature_columns = NON_FEATURE_COLUMNS

    #Names of features in addition to the micro gScores (see get_extra_features)
    extra_feature_names = ()

    def get_gamma(self):
        #Discount per trading day
        if (self.horizon_days < 1):
            raise ValueError(f'Invalid horizon: {self.horizon_days} days')
        return 1 - (1/self.horizon_days)

    def get_extra_features(self, df, tsymbol, path):
        """
        Values of extra_feature_names: DataFrame with these columns and a row for each row of df (micro gScores history).
        path: stock's data directory. A value must be what was known on that date (no future data), and none can be missing.
        """
        return pd.DataFrame(index=df.index, columns=list(self.extra_feature_names), dtype=float)

    def build_rules(self, df, weighted_gscores, risk_appetite):
        """
        Days on which the agent is allowed to buy or sell: (buy_signal, sell_signal, buy_cycle, sell_cycle), see build_rules().
        """
        return build_rules(df, weighted_gscores, risk_appetite)

    def get_training_reward(self, env, action, idx, next_idx):
        """
        Reward for the action (index in env.get_action_types()) taken on day idx, given on day next_idx, the next day on which
        there is something to decide. Called after the action so env has the new position; the last of env.trading_transactions
        is the trade made by a buy or sell.
        """
        return env.get_discounted_reward(idx, next_idx)

    def use_agent(self, env, agent_stats, rules_stats, skip_stats):
        """
        Whether the agent's action is the final one, given the out-of-sample results (otherwise the rules' action is).
        Default: use the learned policy only if it beats the static rules out-of-sample and its skipped rule actions
        have helped on average (if none are scored yet, profit comparison decides).
        """
        better = (compare_profits(agent_stats, rules_stats) == 'Better')
        skip_edge_ok = ((skip_stats['Skips_Scored'] == 0) or (skip_stats['Skip_Edge_Avg_Pct'] > 0))
        return (better and skip_edge_ok)

    def get_environment_class(self):
        #SPOT_environment or its subclass (e.g. for different position or cash management)
        return SPOT_environment

    def get_agent_class(self):
        #SPOT_agent or its subclass (e.g. for a different network or training parameters)
        return SPOT_agent

def get_default_settings():
    return SPOTSettings()

class SPOTDataError(Exception):
    #Raised when a ticker's gScores data can't be used, so a watchlist run can skip it and continue
    pass

class ReplayBuffer:
    #Contiguous pre-allocated NumPy ring buffer for O(1) batch sampling
    def __init__(self, capacity, obs_dim, num_actions):
        self.capacity = int(capacity)
        #Generator.choice without replacement is O(batch_size); legacy np.random.choice permutes the whole buffer
        self.rng = np.random.default_rng()
        self.ptr = 0
        self.size = 0
        self.states = np.empty((self.capacity, obs_dim), dtype=np.float32)
        self.actions = np.empty(self.capacity, dtype=np.int32)
        self.rewards = np.empty(self.capacity, dtype=np.float32)
        self.next_states = np.empty((self.capacity, obs_dim), dtype=np.float32)
        self.not_dones = np.empty(self.capacity, dtype=np.float32)
        self.next_valid = np.empty((self.capacity, num_actions), dtype=bool)

    def __len__(self):
        return self.size

    def add(self, curr_state, action, reward, next_state, not_done, next_valid_actions):
        i = self.ptr
        self.states[i] = curr_state
        self.actions[i] = action
        self.rewards[i] = reward
        self.next_states[i] = next_state
        self.not_dones[i] = not_done
        self.next_valid[i] = next_valid_actions
        self.ptr = ((i + 1) % self.capacity)
        if (self.size < self.capacity):
            self.size += 1

    def sample(self, batch_size):
        idx = self.rng.choice(self.size, size=batch_size, replace=False)
        return (self.states[idx], self.actions[idx], self.rewards[idx],
                self.next_states[idx], self.not_dones[idx], self.next_valid[idx])


def build_rules(df, weighted_gscores, risk_appetite):
    prices = np.asarray(df.Close, dtype=float)
    lsr = np.asarray(df.LSR, dtype=float)
    cecs = np.asarray(df.CECS, dtype=float)
    w_gscores = np.asarray(weighted_gscores, dtype=float)
    n = len(weighted_gscores)
    buy_signal = np.zeros(n, dtype=bool)
    sell_signal = np.zeros(n, dtype=bool)
    buy_cycle = np.zeros(n, dtype=bool)
    sell_cycle = np.zeros(n, dtype=bool)

    high_risk = (risk_appetite == 'high_risk')

    marked_for_buy = False
    marked_for_sell = False

    for time_step in range(mtdpy+2, n):
        weighted_gscore = w_gscores[time_step]
        if (weighted_gscore >= MIN_DISCOUNT_LEVEL) or (marked_for_buy and (weighted_gscore >= NEUTRAL_LEVEL)):
            marked_for_buy = True
            marked_for_sell = False
        else:
            marked_for_buy = False

        if (weighted_gscore <= MIN_PREMIUM_LEVEL):
            marked_for_sell = True

        buy_cycle[time_step] = marked_for_buy
        sell_cycle[time_step] = marked_for_sell

        single_day_rising = (prices[time_step] > prices[time_step-1])
        consec_two_days_rising = (single_day_rising and (prices[time_step-1] > prices[time_step-2]))
        single_day_falling = (prices[time_step] < prices[time_step-1])
        consec_two_days_falling = (single_day_falling and (prices[time_step-1] < prices[time_step-2]))

        buy_signal[time_step] = (marked_for_buy and ((single_day_rising and high_risk) or (consec_two_days_rising and (not high_risk))) and (cecs[time_step] >= 0.5))
        sell_signal[time_step] = (marked_for_sell and ((lsr[time_step] <= -0.5) or (cecs[time_step] <= -0.5)) and ((single_day_falling and (not high_risk)) or (consec_two_days_falling and high_risk)))

    return buy_signal, sell_signal, buy_cycle, sell_cycle

#Environment that is compatible with Gymnasium
class SPOT_environment(gym.Env):
    metadata = {'render_modes': []}

    def __init__(self, tsymbol, risk_appetite, max_cash=MAX_DOLLARS_PER_STOCK, train_end_date=None, test_days=TEST_TRADING_DAYS, settings=None):
        self.settings = settings if (settings is not None) else get_default_settings()
        self.gamma = self.settings.get_gamma()
        if (risk_appetite not in self.settings.trading_profiles):
            raise ValueError(f'Unsupported trading profile: {risk_appetite}')

        self.risk_appetite = risk_appetite
        self.max_cash = max_cash
        self.remaining_cash = max_cash
        self.ticker = tsymbol
        self.min_start_index, _ = gut.get_min_trading_days()
        self.max_trading_days = MAX_TRADING_DAYS #2 years to give room for gScore cycles
        self.steps = self.max_trading_days
        self.random_start_index = 0
        self.init_SPOT_RL_env_data(tsymbol)
        self.init_train_test_split(train_end_date, test_days)
        self.action_space = spaces.Discrete(len(self.action_types))
        self.observation_space = spaces.Box(self.SPOT_vals_mins, self.SPOT_vals_maxs, dtype=np.float32)
        self.reset_position()

    def reset(self, seed=None, options=None):
        #Seed gymnasium's RNG (self.np_random) for reproducibility
        super().reset(seed=seed)

        #step 0
        self.curr_step = 0
        #Reset position, cash and buy block for new episode
        self.reset_position()
        if (options is not None) and ('start_index' in options):
            #Deterministic episode (testing/daily use) over [start_index, end_index)
            start_index = int(options['start_index'])
            end_index = int(options.get('end_index', self.num_rows))
            if ((start_index < self.min_start_index) or (end_index > self.num_rows) or ((end_index - start_index) < 2)):
                raise ValueError(f'Invalid episode range [{start_index}, {end_index}) for {self.ticker}')
            self.random_start_index = start_index
            self.steps = (end_index - start_index)
        else:
            #Training episode: random starting point such that the whole episode stays within training data
            self.random_start_index = int(self.np_random.integers(low=self.min_start_index, high=(self.train_end_index - self.max_trading_days + 1)))
            self.steps = self.max_trading_days

        #reset trade transactions for episode
        self.trading_transactions = []

        obs, _ = self.take_obs_step()
        self._last_valid_actions = self.get_valid_actions()
        info = {'valid_actions': self._last_valid_actions}
        return obs, info

    def get_observation(self, idx):
        #New observation from pre-allocated float32 matrix (avoids DataFrame.iloc and np.append per step)
        obs = self.obs_matrix[idx].copy()
        obs[-1] = 1.0 if (self.start_buy_index >= 0) else 0.0
        return obs

    def take_obs_step(self):
        obs = self.get_observation(self.random_start_index + self.curr_step)
        self.curr_step += 1
        done = (self.curr_step > (self.steps - 1))
        return obs, done

    def reset_position(self):
        self.start_buy_index = -1
        self.first_buy_step = -1
        self.buy_block_num = 1
        self.remaining_cash = self.max_cash
        self.pos_cost = 0.0
        self.pos_qty = 0.0

    def get_buy_quantity(self, idx):
        #Fibonacci based buy quantity (same as what step() would buy at idx)
        if (self.start_buy_index < 0):
            #First buy is fib(1)
            return 1

        buy_block_num = self.buy_block_num if self.buy_cycle[idx] else 1
        return min(gut.get_nth_fib(buy_block_num), (self.remaining_cash//self.prices[idx]))

    def get_valid_actions(self):
        idx = (self.random_start_index + self.curr_step - 1)
        price = self.prices[idx]
        buy_valid = bool(self.buy_signal[idx] and (self.remaining_cash >= price))
        sell_valid = False

        if (self.start_buy_index >= 0):
            cost, quantity = self.pos_cost, self.pos_qty
            if (price > (cost/quantity)):
                buy_valid = False

            sell_valid = bool(self.sell_signal[idx] and (cost < (quantity*price)))

        #Buy valid, Hold valid, Sell valid
        return np.array([buy_valid, True, sell_valid], dtype=bool)


    def step(self, action):
        reward = 0
        trade_step = (self.random_start_index + self.curr_step - 1)

        #Rule based action (reuse cached valid_actions from reset/previous step)
        if (not self._last_valid_actions[action]):
            action = 1 #Hold

        if (not self.buy_cycle[trade_step]):
            self.buy_block_num = 1

        #Save the action (exclude saving hold actions): 2 == 'Sell', 0 == 'Buy', 1 == 'Hold'
        if (action == 2):
            if (self.start_buy_index >= 0):
                #Gain was already rewarded day by day (mark-to-market) so selling itself has no extra reward
                price = self.prices[trade_step]
                quantity, avg_price, return_pct = self.get_position_return(trade_step)
                self.trading_transactions.append({'Date': self.Dates[trade_step], 'Action': 'Sell', 'Price': round(price, 3), 'Quantity': quantity, 'Avg_Price': round(avg_price, 3), 'Return_Pct': round(return_pct, 3), 'Profit': round(quantity*(price - avg_price), 3), 'Days_Held': (trade_step - self.first_buy_step)})
                self.reset_position()
        elif (action == 0):
            #Buy side bookkeeping
            price = self.prices[trade_step]
            buy_q = self.get_buy_quantity(trade_step)
            if (self.start_buy_index < 0):
                self.start_buy_index = len(self.trading_transactions)
                self.first_buy_step = trade_step
                #First buy is fib(1), so next buy uses fib(2)
                self.buy_block_num = 2
            else:
                self.buy_block_num += 1

            self.remaining_cash -= (buy_q*price)
            rounded_price = round(price, 3)
            self.pos_cost += (rounded_price*float(buy_q))
            self.pos_qty += float(buy_q)

            self.trading_transactions.append({'Action': 'Buy', 'Date': self.Dates[trade_step], 'Price': rounded_price, 'Quantity': buy_q})

        #Get new observation
        obs, done = self.take_obs_step()

        #Mark-to-market reward: change in value of the position held into the next day
        next_step = (self.random_start_index + self.curr_step - 1)
        reward = self.get_mark_to_market_reward(trade_step, next_step)

        episode_trade_transactions = []
        if done:
            episode_trade_transactions = list(self.trading_transactions)
            if (self.start_buy_index >= 0):
                #No corresponding sale for buy(s) by the end of the episode: mark it incomplete with unrealized return
                next_price = self.prices[next_step]
                quantity, avg_price, return_pct = self.get_position_return(next_step)
                episode_trade_transactions.append({'Date': self.Dates[next_step], 'Action': 'Incomplete', 'Price': round(next_price, 3), 'Quantity': quantity, 'Avg_Price': round(avg_price, 3), 'Return_Pct': round(return_pct, 3), 'Profit': round(quantity*(next_price - avg_price), 3), 'Days_Held': (next_step - self.first_buy_step), 'Notes': INCOMPLETE_NOTE})

        self._last_valid_actions = self.get_valid_actions()
        info = {'valid_actions': self._last_valid_actions, 'episode_trade_transactions': episode_trade_transactions}
        #Episode end is a time limit (data window), not a terminal state, so report it as truncated
        #so that learning keeps bootstrapping value beyond the last step
        return obs, reward, False, done, info

    def find_next_decision(self, idx, last_idx):
        #First day from idx to last_idx on which a buy or sell is allowed for the current position (which only changes on
        #such days), and its valid actions. Returns last_idx if there is none: Hold is the only choice until then
        has_position = (self.start_buy_index >= 0)
        avg_price = (self.pos_cost/self.pos_qty) if has_position else 0.0
        for day in self.signal_days[np.searchsorted(self.signal_days, idx):]:
            if (day > last_idx):
                break
            price = self.prices[day]
            buy_valid = bool(self.buy_signal[day] and (self.remaining_cash >= price) and ((not has_position) or (price <= avg_price)))
            sell_valid = bool(has_position and self.sell_signal[day] and (self.pos_cost < (self.pos_qty*price)))
            if (buy_valid or sell_valid):
                return int(day), np.array([buy_valid, True, sell_valid], dtype=bool)

        return last_idx, np.array([False, True, False], dtype=bool)

    def get_discounted_reward(self, start_idx, end_idx):
        #Discounted sum of the daily rewards for holding the current position from start_idx to end_idx
        if (self.start_buy_index < 0):
            return 0.0

        discounted_change = ((self.discounted_changes[end_idx] - self.discounted_changes[start_idx])/(self.gamma**start_idx))
        return (self.pos_qty*discounted_change*100)/self.max_cash/10

    def move_to_day(self, idx):
        #Go directly to a later day of the episode. Only for days between which Hold is the only valid action
        trade_step = (self.random_start_index + self.curr_step - 1)
        #Same as what step() does on each of the days
        if (not self.buy_cycle[trade_step:idx].all()):
            self.buy_block_num = 1
        self.curr_step = (idx - self.random_start_index)
        obs, done = self.take_obs_step()
        self._last_valid_actions = self.get_valid_actions()
        return obs, done

    def render(self):
        #action not required
        pass

    def init_SPOT_RL_env_data(self, tsymbol):
        path = gut.get_tickers_dir()
        try:
            #Get gscores history
            df = pd.read_csv(path / f'{tsymbol}/{tsymbol}_micro_gscores.csv', index_col='Unnamed: 0')
        except FileNotFoundError:
            raise SPOTDataError(f'Micro gScores not found for {tsymbol}. Please run gScore historian tool before using this tool')

        try:
            #overall gScore using PCA
            weighted_gscore = pd.read_csv(path / f'{tsymbol}/{tsymbol}_weighted_gscores.csv', index_col='Unnamed: 0')
        except FileNotFoundError:
            raise SPOTDataError(f'Weighted gScores not found for {tsymbol}. Please run gScore historian tool before using this tool')

        if (len(weighted_gscore) != len(df)):
            raise SPOTDataError(f'Micro and weighted gScores history lengths differ for {tsymbol}. Please rerun gScore historian tool')

        #Filter out parts not needed for RL
        self.SPOT_vals = df.drop(self.settings.non_feature_columns, axis=1, errors='ignore')
        if self.settings.extra_feature_names:
            self.SPOT_vals = pd.concat([self.SPOT_vals, self.get_extra_features(df, tsymbol, path / f'{tsymbol}')], axis=1)
        self.feature_cols = list(self.SPOT_vals.columns)
        vals_np = self.SPOT_vals.to_numpy(dtype=np.float32, copy=True)
        self.num_rows = len(vals_np)
        #Pre-append trailing column for have_bought flag
        self.obs_matrix = np.hstack([vals_np, np.zeros((self.num_rows, 1), dtype=np.float32)])

        #Precompute rules
        self.buy_signal, self.sell_signal, self.buy_cycle, self.sell_cycle = self.settings.build_rules(df, weighted_gscore.Weighted_gScores, self.risk_appetite)

        #Price history corresponding to steps
        self.prices = np.asarray(df.Close, dtype=float)
        #Days on which the rules may allow something other than Hold
        self.signal_days = np.flatnonzero(self.buy_signal | self.sell_signal)
        #Running total of discounted daily price changes (see get_discounted_reward)
        self.discounted_changes = np.append(0.0, np.cumsum(np.diff(self.prices)*(self.gamma**np.arange(self.num_rows - 1))))
        #Get the dates for testing
        self.Dates = np.asarray(df.Date)
        #Need min/max for gymnasium
        self.SPOT_vals_mins = np.append(vals_np.min(axis=0), np.float32(0.0)).astype(np.float32)
        self.SPOT_vals_maxs = np.append(vals_np.max(axis=0), np.float32(1.0)).astype(np.float32)

        #Basic action types
        self.action_types = ('Buy', 'Hold', 'Sell')

        #Trade transactions
        self.trading_transactions = []
        self._last_valid_actions = np.array([False, True, False], dtype=bool)

    def get_extra_features(self, df, tsymbol, path):
        names = list(self.settings.extra_feature_names)
        features = self.settings.get_extra_features(df, tsymbol, path)
        if ((list(features.columns) != names) or (len(features) != len(df))):
            raise SPOTDataError(f'Extra features for {tsymbol} do not match their names or the gScores history')

        features = features.reset_index(drop=True).astype(float)
        #A missing value would make all the network's outputs invalid
        if (not np.isfinite(features.to_numpy()).all()):
            raise SPOTDataError(f'Extra features for {tsymbol} have missing values')
        return features

    def init_train_test_split(self, train_end_date, test_days):
        n = self.num_rows
        if (train_end_date is None):
            #New split: hold out most recent test_days for testing
            self.train_end_index = (n - test_days)
        else:
            #gScores history is a rolling window so locate the split by date rather than index
            #Dates are in YYYY-MM-DD format so string ordering is chronological
            self.train_end_index = int(np.searchsorted(self.Dates, train_end_date, side='right'))

        if ((self.train_end_index <= self.min_start_index) or (self.train_end_index >= n)):
            raise SPOTDataError(f'Invalid train/test split for {self.ticker} (train end index {self.train_end_index}, history length {n})')

        #Last date used for training
        self.train_end_date = str(self.Dates[self.train_end_index-1])

    def has_sufficient_training_data(self):
        return ((self.train_end_index - self.min_start_index) >= self.max_trading_days)

    def get_feature_names(self):
        return self.feature_cols + ['have_bought']

    def get_action_types(self):
        #Need to know the type of actions for logging agent transactions
        return self.action_types

    def get_position_return(self, idx):
        #Quantity, average price and return percentage of current position at idx price
        if (self.start_buy_index < 0):
            return 0, 0.0, 0.0

        cost, quantity = self.pos_cost, self.pos_qty
        if ((cost <= 0) or (quantity <= 0)):
            return 0, 0.0, 0.0

        return_pct = ((((quantity*self.prices[idx]) - cost)*100)/cost)
        return quantity, (cost/quantity), return_pct

    def get_mark_to_market_reward(self, curr_idx, next_idx):
        if (self.start_buy_index < 0):
            #In cash
            return 0.0

        cost, quantity = self.pos_cost, self.pos_qty
        if (cost <= 0):
            return 0.0

        #Percentage change of position value relative to max cash (to allow agent to learn when to scale position)
        change_pct = ((quantity*(self.prices[next_idx] - self.prices[curr_idx])*100)/self.max_cash)

        #Scaled down by 10 so that rewards over a buy->sell cycle add up to ~cycle profit (as % of max cash)/10
        return change_pct/10

#SPOT RL trading agent that interacts with SPOT trading
class SPOT_agent():
    def __init__(self, max_episodes, obs_dim, actions, q_network=None, gamma=GAMMA):
        self.gamma = tf.constant(gamma, dtype=tf.float32)
        #Start with exploration
        self.epsilon = 1.0
        #Linear decay for balancing exploitation
        self.epsilon_decay = self.epsilon/max_episodes
        self.max_actions = len(actions)
        self.action_types = actions
        self.bought = False
        self.batch_size = 256
        self.obs_dim = obs_dim
        self.steps = 0
        #Steps are decisions (days on which a buy or sell is allowed). At each interval the learner network is trained on
        #several batches in a single TensorFlow call (separate calls cost more than the training itself), then copied to the target network
        self.target_networks_update_interval_steps = 128
        self.train_batches_per_update = 32

        if (q_network is not None):
            #Already trained network (inference only): no replay buffer, target network or optimizer needed
            self.q_learner_network = q_network
            self.saved_experience = None
            self.q_target_network = None
            self._sync_numpy_rollout_weights()
            return

        max_possible_steps = min(5000000, max((self.batch_size + 1), (max_episodes*MAX_TRADING_DAYS + 1)))
        self.saved_experience = ReplayBuffer(capacity=max_possible_steps, obs_dim=obs_dim[0], num_actions=self.max_actions)
        self.q_learner_network = self.build_model()
        self.q_target_network = self.build_model()
        self.q_target_network.trainable = False
        self.update_qtn_weights_from_qln_weights()
        #NumPy copy of learner weights for fast single-state inference (synced lazily after training steps)
        self._sync_numpy_rollout_weights()
        self.optimizer = Adam(learning_rate=0.001)
        self.loss_fn = tf.keras.losses.Huber()
        batches_shape = (self.train_batches_per_update, self.batch_size)
        self._compiled_train_steps = tf.function(
            self._train_steps,
            input_signature=[
                tf.TensorSpec(shape=(*batches_shape, obs_dim[0]), dtype=tf.float32),
                tf.TensorSpec(shape=batches_shape, dtype=tf.int32),
                tf.TensorSpec(shape=batches_shape, dtype=tf.float32),
                tf.TensorSpec(shape=(*batches_shape, obs_dim[0]), dtype=tf.float32),
                tf.TensorSpec(shape=batches_shape, dtype=tf.float32),
                tf.TensorSpec(shape=(*batches_shape, self.max_actions), dtype=tf.bool),
            ],
        )

    def build_model(self):
        self.model = Sequential([Input(shape=self.obs_dim), Dense(units=32, activation='tanh', name='Dense_input'), Dense(units=32, activation='tanh', name='Dense_intermediate'), Dense(units=self.max_actions, name='Output')])
        return self.model

    def _sync_numpy_rollout_weights(self):
        w = self.q_learner_network.get_weights()
        self._W1, self._b1, self._W2, self._b2, self._W3, self._b3 = w
        self._np_weights_stale = False

    def update_qtn_weights_from_qln_weights(self):
        self.q_target_network.set_weights(self.q_learner_network.get_weights())

    def save_state_transitions(self, curr_state, action, reward, next_state, not_done, next_valid_actions):
        #not_done is 0.0 only for a true terminal state (between 0 and 1 to discount next state for more than one day); next_valid_actions is rule based mask for next state
        self.saved_experience.add(curr_state, action, reward, next_state, not_done, next_valid_actions)
        return

    def _train_step(self, curr_state, action, reward, next_state, not_done, next_valid_actions):
        #Use double deep q-learning (DDQN) algorithm
        #We want to decouple the estimation of action values from selection of actions

        #Estimate next q values in learning network
        ln_next_q_values = self.q_learner_network(next_state, training=False)

        #Rule based actions
        neg_inf = tf.fill(tf.shape(ln_next_q_values), tf.constant(-np.inf, dtype=ln_next_q_values.dtype))
        ln_next_q_values = tf.where(next_valid_actions, ln_next_q_values, neg_inf)

        #Select best valid action in learning network
        ln_max_q_actions = tf.argmax(ln_next_q_values, axis=1, output_type=tf.int32)

        #Estimate next q values in target network
        tn_next_q_values = self.q_target_network(next_state, training=False)

        indices = tf.range(self.batch_size, dtype=tf.int32)

        #Select target network's predicted q values for learner network's best valid actions
        temporal_diff_target_vals = tf.gather_nd(tn_next_q_values, tf.stack([indices, ln_max_q_actions], axis=1))

        #gamma and temporal diff not relevant if it is done
        target_vals = (reward + (self.gamma*temporal_diff_target_vals*not_done))

        with tf.GradientTape() as tape:
            q_values = self.q_learner_network(curr_state, training=True)
            chosen_q_values = tf.gather_nd(q_values, tf.stack([indices, action], axis=1))
            loss = self.loss_fn(target_vals, chosen_q_values)

        grads = tape.gradient(loss, self.q_learner_network.trainable_variables)
        self.optimizer.apply_gradients(zip(grads, self.q_learner_network.trainable_variables))
        return loss

    def _train_steps(self, *batches):
        for i in tf.range(self.train_batches_per_update):
            self._train_step(*[values[i] for values in batches])

    def replay_experience(self):
        if (self.steps % self.target_networks_update_interval_steps):
            return

        if (len(self.saved_experience) > self.batch_size):
            batches = [self.saved_experience.sample(self.batch_size) for _ in range(self.train_batches_per_update)]
            self._compiled_train_steps(*[np.stack(values) for values in zip(*batches)])
            #Defer the NumPy weight copy until default_policy actually needs it
            self._np_weights_stale = True

        self.update_qtn_weights_from_qln_weights()

    def update_epsilon(self):
        self.epsilon -= self.epsilon_decay

    def default_policy(self, state, valid_actions):
        #Fast-path: if neither Buy nor Sell is valid, Hold (index 1) is the only legal move
        if not (valid_actions[0] or valid_actions[2]):
            return 1

        if self._np_weights_stale:
            self._sync_numpy_rollout_weights()

        #Exact float32 NumPy forward pass matching Dense(32, tanh) -> Dense(32, tanh) -> Dense(3)
        x = state.reshape(-1) if (state.ndim > 1) else state
        h1 = np.tanh((x @ self._W1) + self._b1)
        h2 = np.tanh((h1 @ self._W2) + self._b2)
        q = ((h2 @ self._W3) + self._b3)
        #enforce rule based actions
        q[~valid_actions] = -np.inf

        #Get max q value index
        return int(np.argmax(q))

    def epsilon_greedy_policy(self, state, valid_actions):
        #Update steps completed
        self.steps += 1

        #Fast-path: skip RNG and forward pass when Hold is the sole valid action
        if not (valid_actions[0] or valid_actions[2]):
            return 1

        #This can be updated to use backtesting profiles
        if (self.epsilon > np.random.rand()):
            #Pick a random action from valid actions only (rule based);
            action = int(np.random.choice(np.flatnonzero(valid_actions)))
        else:
            #this will still be arbitrary initially
            action = self.default_policy(state, valid_actions)

        return action

def get_model_paths(path, tsymbol, risk_appetite, settings=None):
    name = (settings if (settings is not None) else get_default_settings()).name
    if name:
        risk_appetite = f'{name}_{risk_appetite}'
    model_file = path / f'{tsymbol}/{tsymbol}_spot_rl_{risk_appetite}.keras'
    meta_file = path / f'{tsymbol}/{tsymbol}_spot_rl_{risk_appetite}_meta.json'
    return model_file, meta_file

def create_environment(settings=None, **kwargs):
    settings = settings if (settings is not None) else get_default_settings()
    return settings.get_environment_class()(settings=settings, **kwargs)

def make_env(tsymbol, risk_appetite, train_end_date=None, test_days=TEST_TRADING_DAYS, settings=None):
    if ('SPOT_trading' not in registry):
        register(id='SPOT_trading', entry_point=f'{__name__}:create_environment', max_episode_steps=None)
    return gym.make('SPOT_trading', tsymbol=tsymbol, risk_appetite=risk_appetite, train_end_date=train_end_date, test_days=test_days, settings=settings)

def get_saved_horizon(meta):
    #Models saved before this was configurable don't have it
    return meta.get('horizon_days', GAMMA_HORIZON_DAYS)

def load_saved_agent(tsymbol, path, risk_appetite, max_episodes=MAX_TRAINING_EPISODES, test_days=TEST_TRADING_DAYS, settings=None):
    #Returns (agent, metadata, env) if a compatible saved model exists, else (None, None, None)
    settings = settings if (settings is not None) else get_default_settings()
    model_file, meta_file = get_model_paths(path, tsymbol, risk_appetite, settings)
    if ((not model_file.exists()) or (not meta_file.exists())):
        return None, None, None

    try:
        with open(meta_file) as f:
            meta = json.load(f)
    except (OSError, ValueError):
        print(f'{tsymbol}: Unreadable RL model metadata for {risk_appetite} profile; retraining')
        return None, None, None

    if (meta.get('model_version') != settings.model_version):
        print(f'{tsymbol}: Saved RL model for {risk_appetite} profile is from an older version; retraining')
        return None, None, None

    #Retrain if training settings changed since the saved model was trained
    if ((meta.get('max_episodes') != max_episodes) or (meta.get('test_days') != test_days)):
        print(f"{tsymbol}: Training settings changed for {risk_appetite} profile (episodes {meta.get('max_episodes')} -> {max_episodes}, test_days {meta.get('test_days')} -> {test_days}); retraining")
        return None, None, None

    if (get_saved_horizon(meta) != settings.horizon_days):
        print(f'{tsymbol}: Days ahead changed for {risk_appetite} profile ({get_saved_horizon(meta)} -> {settings.horizon_days}); retraining')
        return None, None, None

    #Make sure saved model is still compatible with current data (feature columns)
    spot_trading_env = make_env(tsymbol, risk_appetite, train_end_date=meta['train_end_date'], settings=settings)
    if (spot_trading_env.unwrapped.get_feature_names() != meta.get('features')):
        print(f'{tsymbol}: gScore features changed since RL model for {risk_appetite} profile was trained; retraining')
        return None, None, None

    #Inference only so optimizer state is not needed
    q_network = load_model(model_file, compile=False)
    obs_dim = spot_trading_env.unwrapped.observation_space.shape
    agent = settings.get_agent_class()(max_episodes=1, obs_dim=obs_dim, actions=spot_trading_env.unwrapped.get_action_types(), q_network=q_network, gamma=settings.get_gamma())
    #Inference only
    agent.epsilon = 0.0
    return agent, meta, spot_trading_env

def spot_agent_training(tsymbol, path, risk_appetite, max_episodes=MAX_TRAINING_EPISODES, test_days=TEST_TRADING_DAYS, settings=None):
    settings = settings if (settings is not None) else get_default_settings()

    #Clear Keras session to avoid ballooning system RAM usage
    tf.keras.backend.clear_session()

    spot_trading_env = make_env(tsymbol, risk_appetite, test_days=test_days, settings=settings)
    env = spot_trading_env.unwrapped

    if (not env.has_sufficient_training_data()):
        print(f'{tsymbol}: Insufficient history to train {risk_appetite} profile: need {env.max_trading_days} trading days after {env.min_start_index} warmup days before train end date {env.train_end_date}. Try a smaller --test_days')
        return None, None, None

    print(f'{tsymbol}: Training {risk_appetite} profile on data up to {env.train_end_date} ({max_episodes} episodes)')

    obs_dim = env.observation_space.shape
    action_types = env.get_action_types()
    spot_trading_agent = settings.get_agent_class()(max_episodes=max_episodes, obs_dim=obs_dim, actions=action_types, gamma=env.gamma)

    #Create dataframe to save trade transactions across all episodes
    columns = list(gut.get_trading_bt_columns())
    columns.append('episode_num')
    columns.append('episode_reward')
    episodes_trade_transactions = []

    #Training loop (random episodes from training data only)
    for episode_num in range(max_episodes):
        #Reset environment for new episodes
        env.reset()
        idx = env.random_start_index
        last_idx = (idx + env.steps - 1)
        episode_first_row = len(episodes_trade_transactions)
        curr_episode_rewards = 0

        #Hold is the only valid action on most days, so there is nothing to choose or learn on them. Go from one decision
        #(day on which a buy or sell is allowed) to the next, with the rewards in between added up and discounted per day.
        #It's the same trading problem as going day by day, with fewer steps
        idx, valid_actions = env.find_next_decision(idx, last_idx)
        while (idx < last_idx):
            curr_state, _ = env.move_to_day(idx)

            #Get action based on policy.
            action = spot_trading_agent.epsilon_greedy_policy(curr_state, valid_actions)
            _, _, _, _, info = env.step(action)

            #The next decision may be after this episode (but always in training data): its value is still relevant since
            #the end of an episode is a time limit, not a terminal state
            next_idx, next_valid_actions = env.find_next_decision((idx + 1), (env.train_end_index - 1))
            reward = settings.get_training_reward(env, action, idx, next_idx)
            next_discount = env.gamma**(next_idx - idx - 1) #For days after the first one, which is discounted in training
            spot_trading_agent.save_state_transitions(curr_state, action, reward, env.get_observation(next_idx), next_discount, next_valid_actions)

            #Accumulate rewards (not discounted) in this episode
            curr_episode_rewards += env.get_mark_to_market_reward(idx, min(next_idx, last_idx))

            #Replay experience
            spot_trading_agent.replay_experience()

            idx, valid_actions = next_idx, next_valid_actions

        #Hold until the end of the episode (if not there yet) to get the trade transactions from it
        if ((env.random_start_index + env.curr_step - 1) < last_idx):
            env.move_to_day(last_idx - 1)
            _, _, _, _, info = env.step(1)

        for tx in info['episode_trade_transactions']:
            episodes_trade_transactions.append({'episode_num': episode_num, 'Date': tx['Date'], 'Action': tx['Action'], 'Price': tx['Price'], 'Quantity': tx['Quantity'], 'Avg_Price': tx.get('Avg_Price', np.nan), 'Return_Pct': tx.get('Return_Pct', np.nan), 'Profit': tx.get('Profit', np.nan), 'Days_Held': tx.get('Days_Held', np.nan), 'Notes': tx.get('Notes', ''), 'episode_reward': np.nan})

        #Save rewards per episode for later reference (adjust back to show approx. gain/loss as percentage of max cash including unrealized)
        if (len(episodes_trade_transactions) > episode_first_row):
            episodes_trade_transactions[-1]['episode_reward'] = round((curr_episode_rewards*10), 3) #round it off to take less display space in CSV file

        #Update epsilon for next episode
        spot_trading_agent.update_epsilon()

    #Save episodes trade transactions and reward information for later reference, testing and debugging
    df_episodes_trade_transactions = pd.DataFrame(episodes_trade_transactions, columns=columns)
    df_episodes_trade_transactions.to_csv(path / f'{tsymbol}/{tsymbol}_rl_episodes_info_{risk_appetite}_profile.csv')

    #Save trained model and metadata so subsequent runs don't need to retrain
    model_file, meta_file = get_model_paths(path, tsymbol, risk_appetite, settings)
    spot_trading_agent.q_learner_network.save(model_file)
    meta = {'model_version': settings.model_version, 'horizon_days': settings.horizon_days, 'ticker': tsymbol, 'risk_appetite': risk_appetite, 'train_end_date': env.train_end_date, 'max_episodes': max_episodes, 'test_days': test_days, 'features': env.get_feature_names(), 'trained_on': time.strftime('%Y-%m-%d %H:%M:%S')}
    with open(meta_file, 'w') as f:
        json.dump(meta, f, indent=2)

    print(f'{tsymbol}: Saved RL model for {risk_appetite} profile to {model_file}')

    #Inference only from here on
    spot_trading_agent.epsilon = 0.0
    return spot_trading_agent, meta, spot_trading_env

def has_current_model(tsymbol, path, risk_appetite, max_episodes, test_days, settings=None):
    #Same checks as load_saved_agent without loading the model and the history
    settings = settings if (settings is not None) else get_default_settings()
    model_file, meta_file = get_model_paths(path, tsymbol, risk_appetite, settings)
    try:
        with open(meta_file) as f:
            meta = json.load(f)
        columns = pd.read_csv(path / f'{tsymbol}/{tsymbol}_micro_gscores.csv', index_col='Unnamed: 0', nrows=0).columns
    except (OSError, ValueError):
        return False
    features = [column for column in columns if (column not in settings.non_feature_columns)] + list(settings.extra_feature_names) + ['have_bought']
    return (model_file.exists() and (meta.get('features') == features) and (meta.get('model_version') == settings.model_version) and (get_saved_horizon(meta) == settings.horizon_days) and (meta.get('max_episodes') == max_episodes) and (meta.get('test_days') == test_days))

def train_ticker(tsymbol, max_episodes, test_days, retrain, settings=None):
    #Runs in a child process. Trained models are saved for the parent process to use
    #One process per CPU so TensorFlow shouldn't use more than one thread in each
    tf.config.threading.set_intra_op_parallelism_threads(1)
    tf.config.threading.set_inter_op_parallelism_threads(1)

    settings = settings if (settings is not None) else get_default_settings()
    path = gut.get_tickers_dir()
    try:
        for risk_appetite in settings.trading_profiles:
            if (retrain or (not has_current_model(tsymbol, path, risk_appetite, max_episodes, test_days, settings))):
                spot_agent_training(tsymbol, path, risk_appetite, max_episodes=max_episodes, test_days=test_days, settings=settings)
    except SPOTDataError as e:
        print(f'{tsymbol}: Skipping. {e}')

def train_tickers_in_parallel(symbols, path, max_episodes, test_days, retrain, settings):
    #Train the tickers that need it, each in its own process. Returns (tickers trained here, tickers that failed)
    to_train = []
    for tsymbol in dict.fromkeys(symbols):
        #Tickers without gScores are reported when their turn comes
        if ((path / f'{tsymbol}/{tsymbol}_micro_gscores.csv').exists() and
            (retrain or (not all(has_current_model(tsymbol, path, risk_appetite, max_episodes, test_days, settings) for risk_appetite in settings.trading_profiles)))):
            to_train.append(tsymbol)

    if (len(to_train) < 2):
        #Starting a process for only one isn't worth it
        return set(), set()

    print(f'Training {len(to_train)} tickers using up to {gut.get_usable_cpu_count()} processes\n', flush=True)
    failed = gut.run_jobs_in_parallel([(tsymbol, train_ticker, (tsymbol, max_episodes, test_days, retrain, settings)) for tsymbol in to_train])
    return set(to_train), set(failed)

def measure_swings(buy_cycle, sell_cycle, start_index, end_index):
    #gScore swings have no fixed period (like an unaligned pendulum) so measure them from history.
    #Swing: first entry into buy cycle (discount zone) -> next entry into sell cycle (premium zone)
    swings = []
    swing_start = -1
    for t in range(max(start_index, 1), end_index):
        if (buy_cycle[t] and (not buy_cycle[t-1]) and (swing_start < 0)):
            swing_start = t
        if (sell_cycle[t] and (not sell_cycle[t-1]) and (swing_start >= 0)):
            swings.append(t - swing_start)
            swing_start = -1

    last = (end_index - 1)
    if buy_cycle[last]:
        current_cycle = 'Buy'
    elif sell_cycle[last]:
        current_cycle = 'Sell'
    else:
        current_cycle = 'Neutral'

    return {'Swings': len(swings),
            'Swing_Median_Days': (int(np.median(swings)) if swings else np.nan),
            'Swing_Min_Days': (min(swings) if swings else np.nan),
            'Swing_Max_Days': (max(swings) if swings else np.nan),
            'Swing_Sample': ('OK' if (len(swings) >= MIN_RELIABLE_SWINGS) else 'Low'),
            'Current_Cycle': current_cycle,
            #Days since current (not yet completed) swing started
            'Current_Swing_Days': ((last - swing_start) if (swing_start >= 0) else np.nan)}

def rules_only_policy(state, valid_actions):
    #Baseline without RL: act whenever the rules give a buy or sell signal (similar to backtester)
    if valid_actions[0]:
        return 0
    if valid_actions[2]:
        return 2
    return 1

def run_policy(spot_trading_env, start_index, end_index, policy, prefix):
    #Run a policy without learning over [start_index, end_index). The last day's action is not executed;
    #it is the suggestion for that day since the position on the last day depends on the preceding days.
    env = spot_trading_env.unwrapped
    curr_state, info = spot_trading_env.reset(options={'start_index': start_index, 'end_index': end_index})
    curr_valid_actions = info['valid_actions']
    done = False
    hold_action = env.get_action_types().index('Hold')
    #Days where the rules allowed a buy/sell but the policy held instead (rules-only policy never skips)
    skips = []

    while not done:
        action = policy(curr_state, curr_valid_actions)
        if (action == hold_action):
            idx = (env.random_start_index + env.curr_step - 1)
            #Buy and sell can't both be valid on the same day (buy needs price <= avg cost, sell needs profit)
            if curr_valid_actions[0]:
                skips.append((idx, 'Buy'))
            elif curr_valid_actions[2]:
                skips.append((idx, 'Sell'))
        curr_state, _, terminated, truncated, info = spot_trading_env.step(action)
        done = (terminated or truncated)
        curr_valid_actions = info['valid_actions']

    transactions = info['episode_trade_transactions']
    last_index = (end_index - 1)
    action_name = env.get_action_types()[policy(curr_state, curr_valid_actions)]
    quantity, avg_price, unrealized_pct = env.get_position_return(last_index)

    sells = [t for t in transactions if t['Action'] == 'Sell']
    incomplete = [t for t in transactions if t['Action'] == 'Incomplete']
    #Total profit in dollars (realized + unrealized) is used to compare policies since quantities differ
    total_profit = sum(t['Profit'] for t in (sells + incomplete))

    stats = {f'{prefix}_Action': action_name,
             f'{prefix}_Quantity': (env.get_buy_quantity(last_index) if action_name == 'Buy' else (quantity if action_name == 'Sell' else 0)),
             f'{prefix}_Trades': len(sells),
             f'{prefix}_Avg_Trade_Pct': (round(np.mean([t['Return_Pct'] for t in sells]), 3) if sells else np.nan),
             f'{prefix}_Avg_Days_Held': (round(np.mean([t['Days_Held'] for t in sells]), 1) if sells else np.nan),
             f'{prefix}_Realized_Pct': round(sum(t['Return_Pct'] for t in sells), 3),
             f'{prefix}_Position': ('Incomplete' if incomplete else 'None'),
             f'{prefix}_Position_Qty': quantity,
             f'{prefix}_Avg_Price': round(avg_price, 3),
             f'{prefix}_Unrealized_Pct': round(unrealized_pct, 3),
             f'{prefix}_Position_Days': (incomplete[0]['Days_Held'] if incomplete else np.nan),
             f'{prefix}_Profit': round(total_profit, 3)}

    return stats, [dict(t, Policy=prefix) for t in transactions], skips

def score_skips(env, skips, end_index, horizon=GAMMA_HORIZON_DAYS):
    #Score each skipped rule action by the price move over the next horizon trading days.
    #Edge is relative to following the rule: a skipped buy is good if price fell, a skipped sell is good if price rose.
    price_col = f'Price_{horizon}d'
    return_col = f'Return_{horizon}d_Pct'
    rows = []
    for idx, skipped in skips:
        price = env.prices[idx]
        row = {'Date': str(env.Dates[idx]), 'Skipped': skipped, 'Price': round(price, 3), price_col: np.nan, return_col: np.nan, 'Edge_Pct': np.nan, 'Outcome': 'Pending'}
        future_idx = (idx + horizon)
        if (future_idx < end_index):
            future_price = env.prices[future_idx]
            return_pct = ((future_price - price)*100/price)
            edge_pct = (-return_pct if (skipped == 'Buy') else return_pct)
            row.update({price_col: round(future_price, 3), return_col: round(return_pct, 3), 'Edge_Pct': round(edge_pct, 3), 'Outcome': ('Good' if (edge_pct > 0) else 'Bad')})
        rows.append(row)

    scored = [r for r in rows if (r['Outcome'] != 'Pending')]
    good = [r for r in scored if (r['Outcome'] == 'Good')]
    stats = {'Skipped_Buys': sum(1 for r in rows if (r['Skipped'] == 'Buy')),
             'Skipped_Sells': sum(1 for r in rows if (r['Skipped'] == 'Sell')),
             'Skips_Scored': len(scored),
             'Skip_Good_Pct': (round((len(good)*100)/len(scored), 1) if scored else np.nan),
             'Skip_Edge_Avg_Pct': (round(np.mean([r['Edge_Pct'] for r in scored]), 3) if scored else np.nan)}

    return stats, pd.DataFrame(rows, columns=['Date', 'Skipped', 'Price', price_col, return_col, 'Edge_Pct', 'Outcome'])

def compare_profits(agent_stats, rules_stats):
    profit_diff = (agent_stats['Agent_Profit'] - rules_stats['Rules_Profit'])
    if (abs(profit_diff) < 0.01):
        return 'Same'
    return 'Better' if (profit_diff > 0) else 'Worse'

def spot_agent_run(tsymbol, path, risk_appetite, agent, meta, spot_trading_env=None, settings=None):
    #Out-of-sample test over all data after the training period for both the trained agent (greedy, no learning)
    #and the rules-only baseline. Also gives suggestions for the latest trading day.
    settings = settings if (settings is not None) else get_default_settings()
    if (spot_trading_env is None):
        spot_trading_env = make_env(tsymbol, risk_appetite, train_end_date=meta['train_end_date'], settings=settings)
    env = spot_trading_env.unwrapped
    start_index = env.train_end_index
    end_index = env.num_rows
    last_index = (end_index - 1)
    agent_policy = lambda state, valid_actions: agent.default_policy(state, valid_actions)
    agent_stats, agent_transactions, agent_skips = run_policy(spot_trading_env, start_index, end_index, agent_policy, 'Agent')
    rules_stats, rules_transactions, _ = run_policy(spot_trading_env, start_index, end_index, rules_only_policy, 'Rules')
    skip_stats, df_skips = score_skips(env, agent_skips, end_index, horizon=settings.horizon_days)

    agent_vs_rules = compare_profits(agent_stats, rules_stats)
    decision_source = 'Agent' if settings.use_agent(env, agent_stats, rules_stats, skip_stats) else 'Rules'

    last_price = env.prices[last_index]
    buy_and_hold_pct = ((last_price - env.prices[start_index])*100/env.prices[start_index])

    #Swing timing over the whole usable history (descriptive only; not used for training)
    swing_stats = measure_swings(env.buy_cycle, env.sell_cycle, (mtdpy + 2), end_index)

    summary = {'Ticker': tsymbol, 'Profile': risk_appetite, 'Date': str(env.Dates[last_index]), 'Price': round(last_price, 3),
               'Agent_Action': agent_stats['Agent_Action'], 'Agent_Quantity': agent_stats['Agent_Quantity'],
               'Rules_Action': rules_stats['Rules_Action'], 'Rules_Quantity': rules_stats['Rules_Quantity'],
               'Agent_vs_Rules': agent_vs_rules, 'Decision_Source': decision_source,
               'Final_Action': (agent_stats if (decision_source == 'Agent') else rules_stats)[f'{decision_source}_Action'],
               'Final_Quantity': (agent_stats if (decision_source == 'Agent') else rules_stats)[f'{decision_source}_Quantity']}
    summary.update(skip_stats)
    summary.update({k: v for k, v in agent_stats.items() if k not in summary})
    summary.update({k: v for k, v in rules_stats.items() if k not in summary})
    summary.update({'Buy_Hold_Pct': round(buy_and_hold_pct, 3)})
    summary.update(swing_stats)
    summary.update({'Test_Start': str(env.Dates[start_index]), 'Test_Days': (end_index - start_index), 'Train_End': meta['train_end_date']})

    pd.DataFrame(agent_transactions + rules_transactions, columns=['Policy', 'Date', 'Action', 'Price', 'Quantity', 'Avg_Price', 'Return_Pct', 'Profit', 'Days_Held', 'Notes']).to_csv(path / f'{tsymbol}/{tsymbol}_rl_test_transactions_{risk_appetite}_profile.csv')
    df_skips.to_csv(path / f'{tsymbol}/{tsymbol}_rl_skips_{risk_appetite}_profile.csv', index=False)
    return summary

def format_policy_line(summary, prefix):
    s = summary
    line = f"{prefix}: {s[prefix+'_Trades']} trades"
    if s[prefix+'_Trades']:
        line += f", avg {s[prefix+'_Avg_Trade_Pct']}% in {s[prefix+'_Avg_Days_Held']} days, realized {s[prefix+'_Realized_Pct']}%"
    if (s[prefix+'_Position'] == 'Incomplete'):
        line += f" | incomplete {s[prefix+'_Position_Qty']} @ {s[prefix+'_Avg_Price']} ({s[prefix+'_Unrealized_Pct']}% unrealized, {s[prefix+'_Position_Days']} days)"
    line += f" | P&L ${s[prefix+'_Profit']}"
    return line

def format_action(summary, prefix):
    action = summary[prefix+'_Action']
    return action if (action == 'Hold') else f"{action} {summary[prefix+'_Quantity']}"

def print_summary(summary, print_swings, horizon=GAMMA_HORIZON_DAYS):
    s = summary
    if print_swings:
        line = f"{s['Ticker']} swings in gScores history: {s['Swings']}"
        if s['Swings']:
            line += f" (median {s['Swing_Median_Days']} days, range {s['Swing_Min_Days']}-{s['Swing_Max_Days']})"
        if (s['Swing_Sample'] == 'Low'):
            line += ' [low sample]'
        line += f" | current: {s['Current_Cycle']} cycle"
        if not pd.isna(s['Current_Swing_Days']):
            line += f", swing in progress for {s['Current_Swing_Days']} days"
        print(line)

    print(f"{s['Ticker']} [{s['Profile']}] {s['Date']} @ {s['Price']}: {format_action(s, 'Final')} (using {s['Decision_Source'].lower()}) | agent {format_action(s, 'Agent')} | rules {format_action(s, 'Rules')}")
    print(f"  Test {s['Test_Start']}..{s['Date']} ({s['Test_Days']} days), agent vs rules: {s['Agent_vs_Rules']}, buy & hold {s['Buy_Hold_Pct']}%")
    print('  ' + format_policy_line(s, 'Agent'))
    print('  ' + format_policy_line(s, 'Rules'))
    line = f"  Agent skips: {s['Skipped_Buys']} buys, {s['Skipped_Sells']} sells, {s['Skips_Scored']} scored ({horizon}d)"
    if s['Skips_Scored']:
        line += f", good {s['Skip_Good_Pct']}%, avg edge {s['Skip_Edge_Avg_Pct']}%"
    print(line)

def run_simulator(watchlist, max_episodes=MAX_TRAINING_EPISODES, test_days=TEST_TRADING_DAYS, retrain=False, settings=None):
    """
    Train (if needed), test and get the latest day's action for each stock in the watchlist.
    settings: SPOTSettings instance (default: get_default_settings())
    Returns the summaries saved in <watchlist>_rl_signals.csv (list of a dict for each stock and trading profile).
    """
    try:
        watch_list = pd.read_csv(watchlist)
        symbols = [str(sym).strip().upper() for sym in watch_list['Symbol'].dropna()]
    except (OSError, ValueError, KeyError):
        print('ERROR: Failed to read watchlist. See sample_watchlist.csv for example')
        sys.exit(-1)

    settings = settings if (settings is not None) else get_default_settings()
    path = gut.get_tickers_dir()
    summaries = []

    print('\nStart Time: ', time.strftime('%x %X'), '\n')

    trained, failed = train_tickers_in_parallel(symbols, path, max_episodes, test_days, retrain, settings)

    for tsymbol in symbols:
        if (tsymbol in failed):
            print(f'{tsymbol}: Skipping. Training failed')
            continue

        ticker_summaries = []
        try:
            for risk_appetite in settings.trading_profiles:
                agent, meta, spot_trading_env = (None, None, None) if (retrain and (tsymbol not in trained)) else load_saved_agent(tsymbol, path, risk_appetite, max_episodes=max_episodes, test_days=test_days, settings=settings)

                if (agent is None):
                    if (tsymbol in trained):
                        #Insufficient history (already reported by the training process)
                        continue
                    agent, meta, spot_trading_env = spot_agent_training(tsymbol, path, risk_appetite, max_episodes=max_episodes, test_days=test_days, settings=settings)
                    if (agent is None):
                        continue
                else:
                    print(f'{tsymbol}: Using saved RL model for {risk_appetite} profile (trained on data up to {meta["train_end_date"]})')

                summary = spot_agent_run(tsymbol, path, risk_appetite, agent, meta, spot_trading_env=spot_trading_env, settings=settings)
                #Swing timing doesn't depend on profile so print it once per ticker
                print_summary(summary, print_swings=(not ticker_summaries), horizon=settings.horizon_days)
                ticker_summaries.append(summary)
        except SPOTDataError as e:
            print(f'{tsymbol}: Skipping. {e}')

        if ticker_summaries:
            pd.DataFrame(ticker_summaries).to_csv(path / f'{tsymbol}/{tsymbol}_rl_signals.csv', index=False)
            summaries.extend(ticker_summaries)

    #Watchlist level summary for daily review e.g. tickers/sample_watchlist_rl_signals.csv
    if summaries:
        watchlist_name = os.path.splitext(os.path.basename(watchlist))[0]
        pd.DataFrame(summaries).to_csv(path / f'{watchlist_name}_rl_signals.csv', index=False)

    print('\nEnd Time: ', time.strftime('%x %X'), '\n')
    return summaries

def main(settings=None):
    #settings: SPOTSettings instance (default: get_default_settings())
    parser = argparse.ArgumentParser(description='Gammath SPOT RL trading agent. For each stock in the watchlist, trains (once) on older gScores history, tests on the most recent held-out period and recommends an action for the latest trading day.')
    parser.add_argument("watchlist", help="A CSV file as watchlist. e.g. sample_watchlist.csv")
    parser.add_argument("--retrain", action='store_true', help="Force retraining even if a saved model exists")
    parser.add_argument("--episodes", type=int, default=MAX_TRAINING_EPISODES, help=f"Training episodes (default {MAX_TRAINING_EPISODES})")
    parser.add_argument("--test_days", type=int, default=TEST_TRADING_DAYS, help=f"Most recent trading days held out for testing when (re)training (default {TEST_TRADING_DAYS})")
    args = parser.parse_args()

    run_simulator(args.watchlist, args.episodes, args.test_days, args.retrain, settings)

if __name__ == '__main__':
    main()
