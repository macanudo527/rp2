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

# R20 of the second review of eprbell/rp2#155: the fee of a transfer (crypto_sent - crypto_received) is a disposal of its coins, also when
# its fiat value rounds to zero with RP2Decimal's 13 decimals, e.g. the fee of a token whose price collapsed. Its cost basis is then a loss.
# The tests run RP2 on input files. Their example: 1 coin bought at $100,000 and sent from Coinbase to Kraken when it's worth
# $0.00000000001, with a fee of 0.004 coins. The fee is worth $0.00000000000004, which is zero for RP2Decimal, and its coins cost $400.
# Before (and in RP2 1.7.2), such a transfer wasn't taxable: the $400 loss wasn't reported. Universal application left the fee coins in
# their lot, so their cost basis went to the coins still held, and when no wallet held the coin anymore the Open Positions report stopped
# with "KeyError: 'B1'", in every country. The Japanese tax report, which lists every transfer with a fee, stopped with "ValueError: invalid
# value: None" when the fee was worth nothing in yen, whether or not the coin was still held.

import unittest
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

from input_file_common import ROOT_PATH, InputRow, RP2Run, run_rp2
from ods_diff import ReportCell, read_sheet_cells

_PURCHASE: InputRow = ["2023-01-10T15:00Z", "Coinbase", "Bob", "", "", "Buy", "B1", 1.0, 100000.0, "", "", "", "i1", ""]
_TRANSFER: InputRow = ["2023-02-01T15:00Z", "Coinbase", "Bob", "Kraken", "Bob", "", "B1", 1.0, 0.00000000001, "", 0.996, "", "t1", ""]
_SALE: InputRow = ["2023-03-01T15:00Z", "Kraken", "Bob", "", "", "Sell", "B1", 0.996, 0.00000000001, 0.0, "", "", "o1", ""]


# The same transaction in another year: the year is the first 4 characters of the timestamp.
def _in_year(row: InputRow, year: int) -> InputRow:
    return [f"{year}{str(row[0])[4:]}", *row[1:]]


# A number of a report as text with 2 decimals (the reports show some values with more digits than they have: e.g. -399.9999999999999).
def _cents(cell: ReportCell) -> str:
    return f"{float(cell.text):.2f}"


class TestTransferFeeWorthNothing(unittest.TestCase):
    def setUp(self) -> None:
        self.maxDiff = None  # pylint: disable=invalid-name

    def _run(self, name: str, in_rows: List[InputRow], out_rows: List[InputRow], intra_rows: List[InputRow], per_wallet: bool = False) -> RP2Run:
        return run_rp2(ROOT_PATH / Path("output") / Path(self.__module__) / Path(name), in_rows, out_rows, intra_rows, per_wallet=per_wallet)

    # The disposals of a sheet of the US tax report (Capital Gains or Investment Expenses): units, proceeds, cost basis and gain or loss.
    @staticmethod
    def _get_disposals(run_result: RP2Run, sheet: str) -> List[List[str]]:
        rows: List[List[ReportCell]] = read_sheet_cells(run_result.get_report_path("tax_report_us"), sheet) or []
        return [[cells[0].text, _cents(cells[4]), _cents(cells[5]), _cents(cells[8])] for cells in rows if len(cells) > 8 and cells[1].text == "B1"]

    # The example, with the rest of the coin sold: the fee is a $400 loss (Investment Expenses), with both universal application (2023) and
    # per-wallet application (2025). Before, universal application stopped with "KeyError: 'B1'" and per-wallet application didn't report
    # the fee.
    def test_fee_worth_nothing_is_a_loss(self) -> None:
        for year, per_wallet in ((2023, False), (2025, True)):
            with self.subTest(year=year, per_wallet=per_wallet):
                run_result = self._run(
                    f"fee_worth_nothing_{year}",
                    [_in_year(_PURCHASE, year)],
                    [_in_year(_SALE, year)],
                    [_in_year(_TRANSFER, year)],
                    per_wallet=per_wallet,
                )
                self.assertEqual(run_result.returncode, 0, msg=run_result.output)
                want_fees: List[List[str]] = [["0.004", "0.00", "400.00", "-400.00"]]
                self.assertEqual(self._get_disposals(run_result, "Investment Expenses"), want_fees)
                want_sales: List[List[str]] = [["0.996", "0.00", "99600.00", "-99600.00"]]
                self.assertEqual(self._get_disposals(run_result, "Capital Gains"), want_sales)

    # The example without the sale, and with 1 more coin bought at $100,000 with the first one: the Open Positions report shows the 1.996
    # coins left at their cost of $100,000 per unit, in both wallets. Before, they cost $100,200.40 per unit ($200,000 for 1.996 coins):
    # the $400 of the fee coins were added to them.
    def test_open_positions_after_a_fee_worth_nothing(self) -> None:
        purchase: InputRow = [*_PURCHASE[:7], 2.0, *_PURCHASE[8:]]
        run_result = self._run("open_positions_after_a_fee_worth_nothing", [purchase], [], [_TRANSFER])
        self.assertEqual(run_result.returncode, 0, msg=run_result.output)
        # Holder, exchange, units, cost basis per unit and cost basis of each wallet.
        rows: List[List[ReportCell]] = read_sheet_cells(run_result.get_report_path("open_positions"), "Asset - Exchange") or []
        positions: List[List[str]] = [[cells[column].text for column in (1, 2, 3, 4, 5)] for cells in rows if cells[0].text == "B1"]
        want_positions: List[List[str]] = [["Bob", "Coinbase", "1.0", "100000.0", "100000.0"], ["Bob", "Kraken", "0.996", "100000.0", "99600.0"]]
        self.assertEqual(positions, want_positions)
        want_fees: List[List[str]] = [["0.004", "0.00", "400.00", "-400.00"]]
        self.assertEqual(self._get_disposals(run_result, "Investment Expenses"), want_fees)

    # The example, with the rest of the coin sold, with universal application in every country: the run completes and writes the Open
    # Positions report. Before, it stopped with "KeyError: 'B1'" in that report.
    def test_fee_worth_nothing_in_every_country(self) -> None:
        # The command of each country, and the environment variables it needs.
        commands: List[Tuple[Sequence[str], Dict[str, str]]] = [
            (["rp2_us", "-m", "fifo"], {}),
            (["rp2_es"], {}),
            (["rp2_ie"], {}),
            (["rp2_generic", "-m", "fifo"], {"CURRENCY_CODE": "eur", "LONG_TERM_CAPITAL_GAINS": "365"}),
            (["rp2_jp", "-g", "en"], {}),
        ]
        for command, environment in commands:
            with self.subTest(command=command[0]):
                run_result = run_rp2(
                    ROOT_PATH / Path("output") / Path(self.__module__) / Path(f"every_country_{command[0]}"),
                    [_PURCHASE],
                    [_SALE],
                    [_TRANSFER],
                    per_wallet=False,
                    command=command,
                    environment=environment,
                )
                self.assertEqual(run_result.returncode, 0, msg=run_result.output)
                self.assertTrue(run_result.get_report_path("open_positions").exists())

    # The Japanese tax report lists the fee as sold for its value in yen, which rounds to 0. The example without the sale, with 2 coins
    # bought: the Open Positions report didn't stop before, but the Japanese tax report stopped with "ValueError: invalid value: None"
    # (RP2 1.7.2 too).
    def test_fee_worth_nothing_in_the_japanese_report(self) -> None:
        purchase: InputRow = [*_PURCHASE[:7], 2.0, *_PURCHASE[8:]]
        run_result = run_rp2(
            ROOT_PATH / Path("output") / Path(self.__module__) / Path("japanese_report"),
            [purchase],
            [],
            [_TRANSFER],
            per_wallet=False,
            command=["rp2_jp", "-g", "en"],
        )
        self.assertEqual(run_result.returncode, 0, msg=run_result.output)
        # Client, type, purchased amount and value, sold amount and value of each row of the 2023 sheet of B1.
        rows: List[List[ReportCell]] = read_sheet_cells(run_result.get_report_path("tax_report_jp"), "B1_2023") or []
        transactions: List[List[str]] = [[cell.text for cell in cells[2:8]] for cells in rows[21:] if len(cells) > 7 and cells[3].text in ("BUY", "FEE")]
        want_transactions: List[List[str]] = [["Coinbase", "BUY", "2.0", "200000.0", "", ""], ["Transfer", "FEE", "", "", "0.004", "0"]]
        self.assertEqual(transactions, want_transactions)


if __name__ == "__main__":
    unittest.main()
