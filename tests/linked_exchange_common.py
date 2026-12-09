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

# Shared helpers of the tests of linked exchanges (see linked_exchange.py): an input with a sheet for each asset, whose IN and OUT tables
# have the columns of linked exchanges, and the runner of an RP2 command on it. Rows are built with buy(), sell() and fee().

import os
import shutil
from pathlib import Path
from subprocess import CompletedProcess, run
from typing import Dict, List, NamedTuple, Optional, Sequence, Union

from input_file_common import RP2Run
from ods_diff import write_ods_input

# A row of the input: text and numbers.
InputRow = List[Union[str, float]]

# The columns of the IN table: the 14 of input_file_common.py, then crypto_fee, exchange_out_asset, exchange_out_unique_id and withholding.
# The OUT table has fiat_fee (a cash fee of a sale), exchange_out_asset and exchange_out_unique_id in the same columns.
HEADER_SECTIONS: str = """
[in_header]
timestamp = 0
asset = 6
exchange = 1
holder = 2
transaction_type = 5
spot_price = 8
crypto_in = 7
fiat_in_no_fee = 9
fiat_in_with_fee = 10
fiat_fee = 11
unique_id = 12
notes = 13
crypto_fee = 14
exchange_out_asset = 15
exchange_out_unique_id = 16
withholding = 17

[out_header]
timestamp = 0
asset = 6
exchange = 1
holder = 2
transaction_type = 5
spot_price = 8
crypto_out_no_fee = 7
crypto_fee = 9
crypto_out_with_fee = 10
fiat_fee = 11
unique_id = 12
notes = 13
exchange_out_asset = 15
exchange_out_unique_id = 16

[intra_header]
timestamp = 0
asset = 6
from_exchange = 1
from_holder = 2
to_exchange = 3
to_holder = 4
spot_price = 8
crypto_sent = 7
crypto_received = 10
unique_id = 12
notes = 13
"""
# Per-wallet application of the US (from 2025), with the dates in UTC.
US_COUNTRY_SECTION: str = "\n[country.us]\ntimezone = UTC\n"
IN_HEADER: InputRow = [
    "Timestamp",
    "Exchange",
    "Holder",
    "",
    "",
    "Type",
    "Asset",
    "Crypto In",
    "Spot Price",
    "In No Fee",
    "In With Fee",
    "Fiat Fee",
    "Unique ID",
    "Notes",
    "Crypto Fee",
    "Exchange Out Asset",
    "Exchange Out Unique ID",
    "Withholding",
]
OUT_HEADER: InputRow = [
    "Timestamp",
    "Exchange",
    "Holder",
    "",
    "",
    "Type",
    "Asset",
    "Crypto Out",
    "Spot Price",
    "Crypto Fee",
    "Out With Fee",
    "Fiat Fee",
    "Unique ID",
    "Notes",
    "",
    "Exchange Out Asset",
    "Exchange Out Unique ID",
    "",
]


# The IN and OUT rows of an asset.
class AssetRows(NamedTuple):
    in_rows: List[InputRow]
    out_rows: List[InputRow]


# A BUY of the given asset (crypto_in units at spot_price), with a cash fee (fiat_fee) or a crypto fee (crypto_fee), the link to the sale of
# an exchange (out_asset and out_unique_id) and a withholding, if given.
def buy(
    timestamp: str,
    asset: str,
    crypto_in: float,
    spot_price: float,
    unique_id: str,
    fiat_fee: Union[str, float] = "",
    crypto_fee: Union[str, float] = "",
    out_asset: str = "",
    out_unique_id: str = "",
    withholding: str = "",
    exchange: str = "Coinbase",
    transaction_type: str = "Buy",
) -> InputRow:
    result: InputRow = [timestamp, exchange, "Bob", "", "", transaction_type, asset, crypto_in, spot_price, "", "", fiat_fee, unique_id, ""]
    result.extend([crypto_fee, out_asset, out_unique_id, withholding])
    return result


# A SELL of the given asset (crypto_out units at spot_price), with crypto_fee units of fee or a cash fee (fiat_fee), if given.
def sell(
    timestamp: str,
    asset: str,
    crypto_out: float,
    spot_price: float,
    unique_id: str,
    crypto_fee: float = 0.0,
    exchange: str = "Coinbase",
    fiat_fee: Union[str, float] = "",
) -> InputRow:
    return [timestamp, exchange, "Bob", "", "", "Sell", asset, crypto_out, spot_price, crypto_fee, "", fiat_fee, unique_id, "", "", "", "", ""]


# A FEE of crypto_fee units of the given asset, linked to the sale of an exchange (out_asset and out_unique_id), if given.
def fee(timestamp: str, asset: str, crypto_fee: float, spot_price: float, unique_id: str, out_asset: str = "", out_unique_id: str = "") -> InputRow:
    return [timestamp, "Coinbase", "Bob", "", "", "Fee", asset, 0.0, spot_price, crypto_fee, "", "", unique_id, "", "", out_asset, out_unique_id, ""]


# Empties output_dir and writes there the input (a sheet for each asset, with its IN and OUT rows) and the configuration, with country_section.
# Returns the paths of the configuration and of the input.
def write_input(output_dir: Path, asset_2_rows: Dict[str, AssetRows], country_section: str = US_COUNTRY_SECTION) -> List[Path]:
    shutil.rmtree(output_dir, ignore_errors=True)
    output_dir.mkdir(parents=True)
    sheets: Dict[str, List[InputRow]] = {}
    for asset, rows in asset_2_rows.items():
        sheet: List[InputRow] = [["IN"], IN_HEADER, *rows.in_rows, ["TABLE END"]]
        if rows.out_rows:
            sheet.extend([["OUT"], OUT_HEADER, *rows.out_rows, ["TABLE END"]])
        sheets[asset] = sheet
    input_path: Path = output_dir / Path("input.ods")
    write_ods_input(input_path, sheets)
    configuration_path: Path = output_dir / Path("config.ini")
    general_section: str = f"[general]\nassets = {', '.join(asset_2_rows)}\nexchanges = Coinbase, Kraken\nholders = Bob\n"
    configuration_path.write_text(general_section + HEADER_SECTIONS + country_section, encoding="utf-8")
    return [configuration_path, input_path]


# Writes the input in output_dir (see write_input()), then runs command (e.g. ["rp2_us", "-m", "fifo"]) on it, with the given environment
# variables added to those of the test. The reports are in output_dir/reports, with the name of output_dir as prefix.
def run_rp2_on(
    output_dir: Path,
    asset_2_rows: Dict[str, AssetRows],
    command: Sequence[str] = ("rp2_us", "-m", "fifo"),
    country_section: str = US_COUNTRY_SECTION,
    environment: Optional[Dict[str, str]] = None,
) -> RP2Run:
    configuration_path, input_path = write_input(output_dir, asset_2_rows, country_section)
    report_dir: Path = output_dir / Path("reports")
    prefix: str = f"{output_dir.name}_"
    result: CompletedProcess[str] = run(
        [*command, "-o", str(report_dir), "-p", prefix, str(configuration_path), str(input_path)],
        check=False,
        capture_output=True,
        text=True,
        env={**os.environ, **(environment or {})},
    )
    return RP2Run(result.returncode, result.stdout + result.stderr, report_dir, prefix)
