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

# R10 of the second review of eprbell/rp2#155: the end of the report and -a. Without -t, a report ends on the date of the last transaction of
# the assets it covers: with -a, of the selected asset only. So rp2_us -a B1 can end in 2024 and use universal application, while a report of
# all the assets applies per-wallet application to B1 from 2025. The review decided to keep this behavior, and asked to log the end of the
# report, to warn when the selected asset still holds units at a report end before the switch, and to test a run without -a.
# The example: 1 B1 bought on Coinbase on June 1st, 2024 and never sold or moved, and 1 B2 bought on February 1st, 2025.

import unittest
from pathlib import Path
from typing import List, Sequence

from input_file_common import ROOT_PATH, InputRow, RP2Run, run_rp2
from ods_diff import ReportCell, read_sheet_cells

_B1_PURCHASE: InputRow = ["2024-06-01T15:00Z", "Coinbase", "Bob", "", "", "Buy", "B1", 1.0, 100.0, "", "", "", "b1", ""]
_B1_SALE: InputRow = ["2024-07-01T15:00Z", "Coinbase", "Bob", "", "", "Sell", "B1", 1.0, 200.0, 0.0, "", "", "s1", ""]
_B2_PURCHASE: InputRow = ["2025-02-01T15:00Z", "Coinbase", "Bob", "", "", "Buy", "B2", 1.0, 50.0, "", "", "", "b2", ""]
_WARNING: str = (
    "WARNING: B1: the report ends on 2024-06-01, the date of the last transaction of B1 (with -a and without -t), before per-wallet application "
    "starts on 2025-01-01, and 1 B1 are still held then: this report uses universal application only. A report of all the assets, or one with "
    "-t on 2025-01-01 or later, can reach the switch and assign these units to the wallets that hold them"
)


class TestReportEnd(unittest.TestCase):
    def setUp(self) -> None:
        self.maxDiff = None  # pylint: disable=invalid-name

    def _run(self, name: str, arguments: Sequence[str], out_rows: List[InputRow]) -> RP2Run:
        output_dir: Path = ROOT_PATH / Path("output") / Path(self.__module__) / Path(name)
        command: List[str] = ["rp2_us", "-m", "fifo", *arguments]
        return run_rp2(output_dir, [_B1_PURCHASE], out_rows, [], command=command, other_asset_2_in_rows={"B2": [_B2_PURCHASE]})

    # The assets of the opening allocation report (Summary sheet): none if there is no report.
    @staticmethod
    def _allocated_assets(run_result: RP2Run) -> List[str]:
        path: Path = run_result.get_report_path("opening_allocation")
        if not path.exists():
            return []
        rows: List[List[ReportCell]] = read_sheet_cells(path, "Summary") or []
        return [cells[0].text for cells in rows if cells and cells[0].text in ("B1", "B2")]

    # A report of all the assets (no -a) ends on February 1st, 2025, the last transaction of the input: B1 still holds its coin then, so
    # its unit is assigned to Coinbase at the switch.
    def test_report_of_all_the_assets(self) -> None:
        run_result = self._run("all_assets", [], [])
        self.assertEqual(run_result.returncode, 0, msg=run_result.output)
        self.assertIn("INFO: Report end: 2025-02-01 (the last transaction of the input)", run_result.output)
        self.assertIn("INFO: B1: universal application before 2025, per-wallet application from 2025", run_result.output)
        self.assertNotIn("WARNING: B1: the report ends", run_result.output)
        want_assets: List[str] = ["B1"]
        self.assertEqual(self._allocated_assets(run_result), want_assets)

    # With -a B1 the report ends on June 1st, 2024, the last transaction of B1, and uses universal application: B1 still holds its coin, so
    # RP2 warns that a report of all the assets, or one with -t, can reach the switch.
    def test_report_of_the_selected_asset(self) -> None:
        run_result = self._run("selected_asset", ["-a", "B1"], [])
        self.assertEqual(run_result.returncode, 0, msg=run_result.output)
        self.assertIn("INFO: Report end: 2024-06-01 (the last transaction of B1, the asset selected with -a)", run_result.output)
        self.assertIn(_WARNING, run_result.output)
        self.assertNotIn("per-wallet application from", run_result.output)
        no_assets: List[str] = []
        self.assertEqual(self._allocated_assets(run_result), no_assets)

    # With -t the report ends on the -t date: with -a B1 -t 2025-03-01 it reaches the switch, so there's no warning.
    def test_selected_asset_with_end_date(self) -> None:
        run_result = self._run("selected_asset_with_end_date", ["-a", "B1", "-t", "2025-03-01"], [])
        self.assertEqual(run_result.returncode, 0, msg=run_result.output)
        self.assertIn("INFO: Report end: 2025-03-01 (the -t date)", run_result.output)
        self.assertNotIn("WARNING: B1: the report ends", run_result.output)
        want_assets: List[str] = ["B1"]
        self.assertEqual(self._allocated_assets(run_result), want_assets)

    # If B1 holds nothing at the end of its report (it was sold in July 2024), there's nothing to assign at the switch: no warning.
    def test_no_warning_without_units(self) -> None:
        run_result = self._run("selected_asset_sold", ["-a", "B1"], [_B1_SALE])
        self.assertEqual(run_result.returncode, 0, msg=run_result.output)
        self.assertIn("INFO: Report end: 2024-07-01 (the last transaction of B1, the asset selected with -a)", run_result.output)
        self.assertNotIn("WARNING: B1: the report ends", run_result.output)


if __name__ == "__main__":
    unittest.main()
