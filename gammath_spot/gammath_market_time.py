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

#Market date/time helpers.
#"Today" means today in the market's timezone (not the computer's) so that the tools give the same
#results irrespective of where they run (e.g. a cloud server in UTC running after a market close).
#The market timezone defaults to US market time and can be changed with the GAMMATH_MARKET_TZ
#environment variable (an IANA timezone name such as 'Asia/Kolkata' [for all of India] or 'Europe/London').
#An environment variable is used so that the setting also applies to the worker processes the tools start.

import os
from datetime import datetime
from zoneinfo import ZoneInfo

MARKET_TZ_ENV_VAR = 'GAMMATH_MARKET_TZ'
DEFAULT_MARKET_TZ = 'America/New_York'

def get_market_tz_name():
    return os.environ.get(MARKET_TZ_ENV_VAR, '').strip() or DEFAULT_MARKET_TZ

def get_market_tz():
    tz_name = get_market_tz_name()
    try:
        return ZoneInfo(tz_name)
    except Exception:
        raise ValueError(f'Invalid market timezone {tz_name!r} in {MARKET_TZ_ENV_VAR} (use an IANA name such as America/New_York)') from None

def market_now():
    return datetime.now(get_market_tz())

def market_today():
    #Today's date in the market timezone
    return market_now().date()

def market_today_str():
    #Today's date in the market timezone as 'YYYY-MM-DD' (format of the dates in the saved files)
    return market_today().isoformat()

def market_date_from_timestamp(ts):
    #Date in the market timezone for a POSIX timestamp (e.g. file modification time)
    return datetime.fromtimestamp(ts, get_market_tz()).date()
