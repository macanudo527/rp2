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

# R13 of the second review of eprbell/rp2#155: the order of the transactions of an instant. Universal application processes in-transactions,
# then out-transactions (e.g. sales), then intra-transactions (transfers). Per-wallet application processes transfers before sales, so that
# coins received at an instant can be sold at that instant. The review decided to keep both orders (changing the universal one would change
# the results of past years), to make the universal one explicit (_universal_processing_order() in input_data.py) and to test it with this
# example from the PR discussion, with FIFO: lot A (1 coin at $100) and lot B (1 coin at $200), then, at the same instant, a sale of 1 coin
# and a transfer from the wallet to itself with a fee of 0.25 coins.

import unittest
from typing import List, NamedTuple, Tuple, cast

from per_wallet_common import AbstractPerWalletTest, _create_configuration, _In, _Intra, _Out

from rp2.abstract_transaction import AbstractTransaction
from rp2.computed_data import ComputedData
from rp2.gain_loss import GainLoss
from rp2.rp2_decimal import ZERO, RP2Decimal
from rp2.tax_engine import compute_tax, compute_tax_per_wallet


# The coins (and their cost basis) that a taxable event took from an original lot.
class _Take(NamedTuple):
    taxable_event: str
    lot: str
    crypto_amount: RP2Decimal
    fiat_cost_basis: RP2Decimal


# Takes are compared in the order of their taxable event, then of their lot.
def _take_order(take: _Take) -> Tuple[str, str]:
    return (take.taxable_event, take.lot)


def _takes(computed_data: ComputedData) -> List[_Take]:
    result: List[_Take] = []
    for entry in computed_data.gain_loss_set:
        gain_loss = cast(GainLoss, entry)
        if gain_loss.acquired_lot is not None:
            lot: str = gain_loss.acquired_lot.original_lot.unique_id
            result.append(_Take(gain_loss.taxable_event.unique_id, lot, gain_loss.crypto_amount, gain_loss.fiat_cost_basis))
    return sorted(result, key=_take_order)


def _total_gain(computed_data: ComputedData) -> RP2Decimal:
    return sum((cast(GainLoss, entry).fiat_gain for entry in computed_data.gain_loss_set), ZERO)


class TestSameInstantOrder(AbstractPerWalletTest):
    # The order of universal application: in-transactions, then out-transactions, then intra-transactions, each class in the order of its
    # rows, whatever the order of the rows of different classes. Here the transfer is in the first row and the second sale in the last.
    def test_universal_order(self) -> None:
        configuration = _create_configuration()
        transactions: List[object] = [
            _Intra("T", "2024-03-01T00:00:00+00:00", "Coinbase", "Kraken", "300", "1", "1"),
            _Out("S1", "2024-03-01T00:00:00+00:00", "Coinbase", "300", "0.5"),
            _In("B", "2024-03-01T00:00:00+00:00", "Coinbase", "Buy", "300", "1"),
            _In("A", "2024-01-02T00:00:00+00:00", "Coinbase", "Buy", "100", "2"),
            _Out("S2", "2024-03-01T00:00:00+00:00", "Coinbase", "300", "0.5"),
        ]
        input_data = self._create_input_data(configuration, transactions)
        order: List[str] = [cast(AbstractTransaction, transaction).unique_id for transaction in input_data.create_all_transaction_set(configuration)]
        want: List[str] = ["A", "B", "S1", "S2", "T"]
        self.assertEqual(order, want)

    # The example, before and after the switch. In 2024 both computations use universal application: the sale takes A, then the fee takes
    # 0.25 coins of B. In 2025 per-wallet application pays the fee first, with 0.25 coins of A, and the sale takes the other 0.75 coins of A
    # and 0.25 coins of B. The split between the two events differs (so do the acquisition dates and holding periods each event gets), but
    # the coins, the cost basis ($150) and the gain ($225) in total are the same. The order of the rows of the sale and of the transfer
    # doesn't change the results.
    def test_sale_and_transfer_fee_at_the_same_instant(self) -> None:
        configuration = _create_configuration()
        universal_takes: List[_Take] = [
            _Take("S", "A", RP2Decimal("1"), RP2Decimal("100")),
            _Take("T", "B", RP2Decimal("0.25"), RP2Decimal("50")),
        ]
        per_wallet_takes: List[_Take] = [
            _Take("S", "A", RP2Decimal("0.75"), RP2Decimal("75")),
            _Take("S", "B", RP2Decimal("0.25"), RP2Decimal("50")),
            _Take("T", "A", RP2Decimal("0.25"), RP2Decimal("25")),
        ]
        for year, want_per_wallet in (("2024", universal_takes), ("2025", per_wallet_takes)):
            sale = _Out("S", f"{year}-03-01T00:00:00+00:00", "Coinbase", "300", "1")
            transfer = _Intra("T", f"{year}-03-01T00:00:00+00:00", "Coinbase", "Coinbase", "300", "1", "0.75")
            for rows, last_transactions in (("sale first", [sale, transfer]), ("transfer first", [transfer, sale])):
                with self.subTest(year=year, rows=rows):
                    transactions: List[object] = [
                        _In("A", f"{year}-01-02T00:00:00+00:00", "Coinbase", "Buy", "100", "1"),
                        _In("B", f"{year}-01-03T00:00:00+00:00", "Coinbase", "Buy", "200", "1"),
                        *last_transactions,
                    ]
                    input_data = self._create_input_data(configuration, transactions)
                    universal = compute_tax(configuration, self._create_accounting_engine(None), input_data)
                    per_wallet = compute_tax_per_wallet(configuration, self._create_accounting_engine(None), input_data)
                    self.assertEqual(_takes(universal), universal_takes)
                    self.assertEqual(_takes(per_wallet), want_per_wallet)
                    want_total_gain: RP2Decimal = RP2Decimal("225")
                    self.assertEqual(_total_gain(universal), want_total_gain)
                    self.assertEqual(_total_gain(per_wallet), want_total_gain)


if __name__ == "__main__":
    unittest.main()
