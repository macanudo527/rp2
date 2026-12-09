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

# R06 of the second review of eprbell/rp2#155: a timestamp of the input gives the same instant on every computer and on every day (see
# timestamp_parser.py). Before, python-dateutil read the whole timestamp: a time zone abbreviation took the meaning of the computer's own
# time zone (2024-12-31 23:30:00 CST was UTC-6 on a computer set to Chicago time, UTC+8 on one set to Shanghai time and an error on one set
# to UTC), GMT+3 was UTC-3, a second offset replaced the first, and a missing part of the date came from the current date. The tests run on
# this computer and, on Unix, on computers set to other time zones (the TZ environment variable sets the computer's time zone, and it can be
# changed at run time only on Unix).

import os
import re
import time
import unittest
from datetime import datetime, timedelta, timezone
from typing import Callable, List, NamedTuple

from dateutil.tz import tzoffset, tzutc

from rp2.configuration import Configuration
from rp2.rp2_error import RP2ValueError

_COMPUTER_TIMEZONES: List[str] = ["UTC", "America/Chicago", "Asia/Shanghai", "America/Los_Angeles"]


# An accepted timestamp, its instant and its offset from UTC.
class _Accepted(NamedTuple):
    text: str
    instant: datetime
    offset: timedelta


def _utc(year: int, month: int, day: int, hour: int, minute: int, second: int = 0, microsecond: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, second, microsecond, tzinfo=timezone.utc)


# The formats of the input files of this repository (the first six), and other formats that python-dateutil reads.
_ACCEPTED: List[_Accepted] = [
    _Accepted("2020-02-01T11:18Z", _utc(2020, 2, 1, 11, 18), timedelta(0)),
    _Accepted("2021-01-01 00:00:00 +0000", _utc(2021, 1, 1, 0, 0), timedelta(0)),
    _Accepted("2021-07-21T10:02:02Z", _utc(2021, 7, 21, 10, 2, 2), timedelta(0)),
    _Accepted("2020-01-21T18:33:14.342Z", _utc(2020, 1, 21, 18, 33, 14, 342000), timedelta(0)),
    _Accepted("2015-01-01 01:03:01+00:00", _utc(2015, 1, 1, 1, 3, 1), timedelta(0)),
    _Accepted("2020-01-01T03:41-0700", _utc(2020, 1, 1, 10, 41), timedelta(hours=-7)),
    _Accepted("2020-12-01 03:59:49 -04:00", _utc(2020, 12, 1, 7, 59, 49), timedelta(hours=-4)),
    _Accepted("2024-12-31 23:30:00 -06:00", _utc(2025, 1, 1, 5, 30), timedelta(hours=-6)),
    _Accepted("2024-12-31 23:30:00+0530", _utc(2024, 12, 31, 18, 0), timedelta(hours=5, minutes=30)),
    _Accepted("2020-01-21T11:15:00+05", _utc(2020, 1, 21, 6, 15), timedelta(hours=5)),
    _Accepted("01/21/2020 11:15 PM -05:00", _utc(2020, 1, 22, 4, 15), timedelta(hours=-5)),
    _Accepted("Tue, 21 Jan 2020 11:15:00 +0000", _utc(2020, 1, 21, 11, 15), timedelta(0)),
    _Accepted("21 Jan 2020 11:15:00,5 GMT", _utc(2020, 1, 21, 11, 15, 0, 500000), timedelta(0)),
    _Accepted("2020-01-21 11:15:00 UTC", _utc(2020, 1, 21, 11, 15), timedelta(0)),
    _Accepted("2024-02-29 09:05 +01:00", _utc(2024, 2, 29, 8, 5), timedelta(hours=1)),
]


class TestTimestamps(unittest.TestCase):
    def setUp(self) -> None:
        self.maxDiff = None  # pylint: disable=invalid-name

    # Runs check on this computer and, on Unix, on a computer set to each of _COMPUTER_TIMEZONES.
    def _on_computers_in_different_time_zones(self, check: Callable[[], None]) -> None:
        check()
        if not hasattr(time, "tzset"):
            return
        old_computer_timezone = os.environ.get("TZ")
        try:
            for computer_timezone in _COMPUTER_TIMEZONES:
                os.environ["TZ"] = computer_timezone
                time.tzset()
                with self.subTest(computer_timezone=computer_timezone):
                    check()
        finally:
            if old_computer_timezone is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_computer_timezone
            time.tzset()

    def _assert_rejected(self, text: str, message: str) -> None:
        with self.subTest(text=text):
            with self.assertRaisesRegex(RP2ValueError, re.escape(message)):
                Configuration.type_check_timestamp_from_string("timestamp", text)

    # The same instant and offset on every computer. A missing second is 0 (e.g. 2020-02-01T11:18Z), and the time zone has the same tzinfo
    # objects that python-dateutil created before: UTC for Z, UTC, GMT and a zero offset, a fixed offset for the others.
    def test_accepted_timestamps(self) -> None:
        def check() -> None:
            for accepted in _ACCEPTED:
                with self.subTest(text=accepted.text):
                    result = Configuration.type_check_timestamp_from_string("timestamp", accepted.text)
                    self.assertEqual(result, accepted.instant)
                    self.assertEqual(result.utcoffset(), accepted.offset)
            self.assertEqual(Configuration.type_check_timestamp_from_string("timestamp", "2020-06-21T23:29:03.117Z").tzinfo, tzutc())
            self.assertEqual(Configuration.type_check_timestamp_from_string("timestamp", "2020-06-21 23:29:03 +00:00").tzinfo, tzutc())
            self.assertEqual(Configuration.type_check_timestamp_from_string("timestamp", "2020-06-21 23:29:03 -04:00").tzinfo, tzoffset(None, -14400))

        self._on_computers_in_different_time_zones(check)

    # Time zone names and abbreviations are rejected on every computer: before, CST was accepted on computers set to Chicago or Shanghai time,
    # with different meanings.
    def test_time_zone_names_and_abbreviations(self) -> None:
        def check() -> None:
            for name in ("CST", "EST", "PDT", "CET", "IST", "America/New_York"):
                text = f"2024-12-31 23:30:00 {name}"
                self._assert_rejected(text, f"Parameter 'timestamp' value has the time zone '{name}', a name or an abbreviation, whose meaning can")

        self._on_computers_in_different_time_zones(check)

    # A time zone name with an offset: before, GMT+3 was UTC-3 and UTC-5 was UTC+5 (the POSIX sign).
    def test_time_zone_names_with_an_offset(self) -> None:
        for name in ("GMT+3", "UTC-5", "EST-5", "UTC+01:00"):
            self._assert_rejected(f"2024-01-01 10:00:00 {name}", f"Parameter 'timestamp' value has the ambiguous time zone '{name}': a time zone name")

    # More than one time zone: before, the last one was used.
    def test_more_than_one_time_zone(self) -> None:
        for time_zones in ("+01:00 +02:00", "+0100+0200", "Z +01:00", "UTC +01:00"):
            self._assert_rejected(f"2024-01-01T10:00:00{time_zones}", f"Parameter 'timestamp' value has more than one time zone ('{time_zones.strip()}')")

    # The time zone must be at the end, right after the time (or AM/PM), and must be valid.
    def test_time_zone_at_the_end(self) -> None:
        for text, rest in (
            ("Mon Jan 1 10:00:00 UTC 2024", "UTC 2024"),
            ("2024-01-01 10:00:00 +01:00 (CET)", "+01:00 (CET)"),
            ("10:00:00 2024-01-01 +00:00", "2024-01-01 +00:00"),
        ):
            self._assert_rejected(
                text,
                f"Parameter 'timestamp' value must end with its time zone, right after the time: a numeric offset (e.g. +01:00), Z, UTC or GMT, not '{rest}'",
            )
        self._assert_rejected("2024-01-01 10:00:00", "Parameter 'timestamp' value has no timezone info: 2024-01-01 10:00:00")
        self._assert_rejected("2024-01-01 10:00:00 +25:00", "Parameter 'timestamp' value has an invalid time zone offset '+25:00'")

    # A date without year, month or day, or with a two-digit year: before, the missing parts came from the current date (Jan 2025 00:00:00Z
    # was January 8th or 9th, depending on the day RP2 ran and on the computer's time zone), and the century of a two-digit year from the
    # current year.
    def test_incomplete_dates(self) -> None:
        def check() -> None:
            for text, missing in (
                ("Jan 2025 00:00:00Z", "day"),
                ("2025 10:00:00 +00:00", "month and day"),
                ("Feb 29 10:00:00 +00:00", "year"),
                ("Monday 10:00:00Z", "year, month and day"),
            ):
                self._assert_rejected(text, f"Parameter 'timestamp' value has no {missing}: a timestamp needs year, month and day")
            self._assert_rejected("01/02/24 10:00:00 +00:00", "Parameter 'timestamp' value has a two-digit year (24): write the year with four digits")
            self._assert_rejected("2024-01-01", "Parameter 'timestamp' value has no time of day (hours and minutes, e.g. 11:15): 2024-01-01")
            self._assert_rejected("2024-01-01 +00:00", "Error parsing parameter 'timestamp': Unknown string format: 2024-01-01 +00:00")

        self._on_computers_in_different_time_zones(check)


if __name__ == "__main__":
    unittest.main()
