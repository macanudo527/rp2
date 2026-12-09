# Copyright 2026 eprbell
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import re
from datetime import datetime, tzinfo
from typing import List, Pattern

from dateutil import tz
from dateutil.parser import parse, parserinfo

from rp2.rp2_error import RP2ValueError

# The timestamps of the input are read so that the same text gives the same instant on every computer and on every day (R06 of the second
# review of eprbell/rp2#155). A timestamp has:
# - a date with year (four digits), month and day, in any order and format that python-dateutil reads (e.g. 2020-01-21, 01/21/2020 or
#   21 Jan 2020);
# - a time of day with hours and minutes, and optional seconds and fraction of a second (e.g. 11:15, 11:15:00 or 11:15:00.342), optionally
#   followed by AM or PM. A missing second is 0;
# - a time zone at the end, right after the time: a numeric offset (e.g. +01:00, -0500 or +05), or Z, UTC or GMT.
# Examples: 2020-01-21 11:15:00+00:00, 2020-02-01T11:18Z and 01/21/2020 11:15 PM -05:00. RP2 reads the time zone itself, and python-dateutil
# reads the date and the time without it. Before, python-dateutil read the whole timestamp, and these gave different results on different
# computers or days, so they are rejected, with an error that says what to write instead:
# - a time zone name or abbreviation (e.g. CST or America/Chicago): python-dateutil read an abbreviation that matches the computer's own time
#   zone as that zone, so 2024-12-31 23:30:00 CST was at UTC-6 on a computer set to Chicago time, at UTC+8 on one set to Shanghai time and an
#   error on one set to UTC;
# - a time zone name with an offset (e.g. GMT+3 or UTC-5): in common usage GMT+3 is 3 hours ahead of UTC, but python-dateutil reads it with
#   the POSIX sign, as 3 hours behind (UTC-03:00);
# - more than one time zone (e.g. 10:00:00+01:00 +02:00): python-dateutil kept the last one;
# - a date without year, month or day (e.g. Jan 2025 00:00:00Z): python-dateutil took the missing part from the current date, so the
#   result depended on the day RP2 ran (January 8th or 9th, depending also on the computer's time zone);
# - a two-digit year (e.g. 01/02/24): its century depended on the current year.

# The time of day: hours and minutes, and optional seconds and fraction of a second. Not after a sign, a digit or a colon, so that the
# hours and minutes of an offset (e.g. +00:00) aren't taken for a time.
_TIME_OF_DAY: Pattern[str] = re.compile(r"(?<![\d:+-])\d{1,2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?")
# AM or PM after the time of day (e.g. PM, pm or p.m.).
_AM_PM: Pattern[str] = re.compile(r"\s*[AaPp]\.?\s?[Mm]\.?(?![A-Za-z])")
# A valid time zone: Z, UTC or GMT, or a numeric offset with two-digit hours and minutes (e.g. +01:00 or -0500) or hours only (e.g. +05).
_TIME_ZONE: Pattern[str] = re.compile(r"(?P<utc>Z|z|UTC|GMT)|(?P<sign>[+-])(?:(?P<hours>\d{2}):?(?P<minutes>\d{2})|(?P<only_hours>\d{1,2}))")
# What can't be a valid time zone, for the error messages: a name with an offset (e.g. GMT+3), more than one time zone (e.g. +01:00 +02:00)
# and a name or an abbreviation (e.g. CST or America/Chicago).
_TIME_ZONE_NAME_WITH_OFFSET: Pattern[str] = re.compile(r"[A-Za-z]+[+-]\d")
_TIME_ZONES: Pattern[str] = re.compile(r"(?:\s*(?:[+-]\d{1,4}(?::\d{2})?|Z|z|UTC|GMT)){2,}\s*")
_TIME_ZONE_NAME: Pattern[str] = re.compile(r"[A-Za-z][A-Za-z0-9_/+-]*")
# The two dates from which python-dateutil takes the parts that a timestamp doesn't have: a part that differs in the two results is missing.
# Both are in leap years and in months with 31 days, so that any day of the input fits in them (e.g. February 29th without a year).
_DEFAULT_DATE_1: datetime = datetime(1904, 1, 1)
_DEFAULT_DATE_2: datetime = datetime(1908, 3, 3)


class _TwoDigitYearError(ValueError):
    def __init__(self, year: int) -> None:
        super().__init__(f"two-digit year {year}")
        self.year: int = year


# Rejects two-digit years: python-dateutil would add the century that puts them within 50 years of the current year (e.g. 24 is 2024 in 2026,
# and 2124 in 2075).
class _FourDigitYearParserInfo(parserinfo):
    def convertyear(self, year: int, century_specified: bool = False) -> int:
        if year < 100 and not century_specified:
            raise _TwoDigitYearError(year)
        return super().convertyear(year, century_specified)


_PARSER_INFO: _FourDigitYearParserInfo = _FourDigitYearParserInfo()


# The instant of a timestamp of the input (see the rules above). name is the name of the field (e.g. timestamp), for the error messages.
def parse_timestamp(name: str, value: str) -> datetime:
    time_of_day = _TIME_OF_DAY.search(value)
    if time_of_day is None:
        # Text that python-dateutil can't read gets its error (e.g. Unknown string format), and a date without a time of day gets RP2's.
        _parse_date_and_time(name, value, value, _DEFAULT_DATE_1)
        raise RP2ValueError(f"Parameter '{name}' value has no time of day (hours and minutes, e.g. 11:15): {value}")
    am_pm = _AM_PM.match(value, time_of_day.end())
    time_zone_start = am_pm.end() if am_pm is not None else time_of_day.end()
    time_zone = _get_time_zone(name, value, value[time_zone_start:].strip())
    date_and_time = value[:time_zone_start]
    result = _parse_date_and_time(name, value, date_and_time, _DEFAULT_DATE_1)
    other_result = _parse_date_and_time(name, value, date_and_time, _DEFAULT_DATE_2)
    missing_parts: List[str] = [
        part
        for part, first, second in (
            ("year", result.year, other_result.year),
            ("month", result.month, other_result.month),
            ("day", result.day, other_result.day),
        )
        if first != second
    ]
    if missing_parts:
        missing: str = missing_parts[0] if len(missing_parts) == 1 else f"{', '.join(missing_parts[:-1])} and {missing_parts[-1]}"
        raise RP2ValueError(
            f"Parameter '{name}' value has no {missing}: a timestamp needs year, month and day (a missing one would come from the day RP2 " f"runs): {value}"
        )
    return result.replace(tzinfo=time_zone)


# The time zone at the end of a timestamp (see the rules above), with the same tzinfo objects that python-dateutil creates: UTC for a zero
# offset, Z, UTC and GMT, and a fixed offset for the others.
def _get_time_zone(name: str, value: str, text: str) -> tzinfo:
    if not text:
        raise RP2ValueError(f"Parameter '{name}' value has no timezone info: {value}")
    match = _TIME_ZONE.fullmatch(text)
    if match is not None:
        if match.group("utc"):
            return tz.UTC
        hours = int(match.group("hours") or match.group("only_hours"))
        minutes = int(match.group("minutes") or "0")
        if hours > 23 or minutes > 59:
            raise RP2ValueError(f"Parameter '{name}' value has an invalid time zone offset '{text}': {value}")
        sign: str = match.group("sign")
        seconds = (hours * 3600 + minutes * 60) * (-1 if sign == "-" else 1)
        return tz.UTC if seconds == 0 else tz.tzoffset(None, seconds)
    if _TIME_ZONE_NAME_WITH_OFFSET.match(text):
        raise RP2ValueError(
            f"Parameter '{name}' value has the ambiguous time zone '{text}': a time zone name with an offset has opposite meanings (e.g. "
            f"GMT+3 is 3 hours ahead of UTC in common usage, and 3 hours behind in POSIX and for the date parser). Write only the numeric "
            f"offset (e.g. +03:00 for 3 hours ahead of UTC): {value}"
        )
    if _TIME_ZONES.fullmatch(text):
        raise RP2ValueError(f"Parameter '{name}' value has more than one time zone ('{text}'): write only one: {value}")
    if _TIME_ZONE_NAME.fullmatch(text):
        raise RP2ValueError(
            f"Parameter '{name}' value has the time zone '{text}', a name or an abbreviation, whose meaning can depend on the computer (e.g. "
            f"CST is US Central time on some computers and China time on others) or on the date. Write a numeric offset (e.g. -06:00), Z or "
            f"UTC: {value}"
        )
    raise RP2ValueError(
        f"Parameter '{name}' value must end with its time zone, right after the time: a numeric offset (e.g. +01:00), Z, UTC or GMT, not " f"'{text}': {value}"
    )


# The date and time of a timestamp without its time zone, with the parts that it doesn't have taken from default.
def _parse_date_and_time(name: str, value: str, text: str, default: datetime) -> datetime:
    try:
        result: datetime = parse(text, parserinfo=_PARSER_INFO, default=default)
    except _TwoDigitYearError as exc:
        raise RP2ValueError(
            f"Parameter '{name}' value has a two-digit year ({exc.year:02d}): write the year with four digits, because the century of a "
            f"two-digit year would depend on the current year: {value}"
        ) from exc
    except Exception as exc:
        raise RP2ValueError(f"Error parsing parameter '{name}': {str(exc)}") from exc
    if result.tzinfo is not None:
        raise RP2ValueError(f"Parameter '{name}' value must have its time zone at the end, right after the time: {value}")
    return result
