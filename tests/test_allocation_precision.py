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

# R34 of the second review of eprbell/rp2#155: at the switch to per-wallet application, the units of the wallets and of the unused lots are
# compared with one precision, RP2Decimal's 13 decimals, the precision of the gain/loss computation and of the allocation. Before, the check
# of the totals used 10 decimals and the allocation 13, so a difference between the two passed the check and then:
# - failed the allocation, with more units in the wallets than in the lots ("Unused lots are insufficient to cover the balance of ...");
# - or silently left units and basis unallocated, with fewer.
# Now such a difference stops the computation at the check, with the difference in the error, and a remainder of a lot below the precision
# is allocated with the last piece of the lot. The examples need amounts with more than 13 decimals, which only the Python API accepts (the
# input parser reads 11): RP2 doesn't support more than its 13 decimals, and these tests check that it stops clearly when they matter.

import unittest
from decimal import Decimal
from typing import List

from per_wallet_common import AbstractPerWalletTest, _create_configuration, _In, _Out

from rp2.computed_data import ComputedData
from rp2.rp2_decimal import RP2Decimal
from rp2.rp2_error import RP2ValueError
from rp2.tax_engine import compute_tax_per_wallet

# A purchase in 2025, so that the computation reaches the switch.
_PURCHASE_AFTER_THE_SWITCH: _In = _In("i99", "2025-02-01T00:00:00+00:00", "Coinbase", "Buy", "100", "1")


# The exact value of a decimal: RP2Decimal compares values rounded to 13 decimals.
def _exact(value: RP2Decimal) -> Decimal:
    return Decimal(value)


class TestAllocationPrecision(AbstractPerWalletTest):
    def _compute(self, transactions: List[object]) -> ComputedData:
        configuration = _create_configuration()
        return compute_tax_per_wallet(configuration, self._create_accounting_engine(None), self._create_input_data(configuration, transactions))

    # The examples of the review, with 10 lots of 1 coin bought in 2024 for $100 each:
    # - 10 sales of 0.99999999999996 coins: each takes its lot whole (it needs all of it, at 13 decimals), but the wallet keeps
    #   0.00000000000004 coins of each, 0.0000000000004 in total, which no unused lot has. Before, the check passed and the allocation
    #   failed with "Unused lots are insufficient to cover the balance of Coinbase/Bob";
    # - with a lot of 5 coins too, 10 sales of 1.00000000000004 coins: each takes its lot whole and 0.00000000000004 coins more (at 13
    #   decimals, the lot covers it), so the wallet keeps 4.9999999999996 coins, while the lot of 5 coins is unused. Before, the check passed
    #   and the allocation silently left 0.0000000000004 coins of the lot, and $0.00000000004 of basis, unallocated.
    def test_difference_above_the_precision_stops_at_the_check(self) -> None:
        lots: List[object] = [_In(f"i{day}", f"2024-01-{day:02d}T00:00:00+00:00", "Coinbase", "Buy", "100", "1") for day in range(1, 11)]
        undershooting_sales: List[object] = [
            _Out(f"o{day}", f"2024-02-{day:02d}T00:00:00+00:00", "Coinbase", "200", "0.99999999999996") for day in range(1, 11)
        ]
        overshooting_sales: List[object] = [_Out(f"o{day}", f"2024-02-{day:02d}T00:00:00+00:00", "Coinbase", "200", "1.00000000000004") for day in range(1, 11)]
        five_coins: _In = _In("i11", "2024-01-20T00:00:00+00:00", "Coinbase", "Buy", "100", "5")
        for description, transactions, error in (
            (
                "wallet with more units",
                [*lots, *undershooting_sales, _PURCHASE_AFTER_THE_SWITCH],
                r"Total wallet balance \(4\.0E-13\) doesn't match unused lot amount \(0\) at the switch to per-wallet application: they differ by "
                r"4\.0E-13, more than RP2's precision \(13 decimals\)",
            ),
            (
                "wallet with fewer units",
                [*lots, five_coins, *overshooting_sales, _PURCHASE_AFTER_THE_SWITCH],
                r"Total wallet balance \(4\.99999999999960\) doesn't match unused lot amount \(5\) at the switch to per-wallet application: they "
                r"differ by -4\.0E-13, more than RP2's precision \(13 decimals\)",
            ),
        ):
            with self.subTest(description=description), self.assertRaisesRegex(RP2ValueError, error):
                self._compute(transactions)

    # A difference below the precision passes the check, and the allocation gives the wallet all the unused units and their basis. Example:
    # lots of 1 coin and of 5 coins, bought in 2024 for $100 each, and a sale of 1.00000000000003 coins, which takes the first lot whole and
    # 0.00000000000003 coins more: the wallet keeps 4.99999999999997 coins, and the unused lot has 5. The wallet gets the 5 coins and their
    # $500 of basis. Before, it got 4.99999999999997 coins, and 0.00000000000003 coins and $0.000000000003 of basis were left out.
    def test_remainder_below_the_precision_is_allocated(self) -> None:
        computed_data = self._compute(
            [
                _In("i1", "2024-01-01T00:00:00+00:00", "Coinbase", "Buy", "100", "1"),
                _In("i2", "2024-01-02T00:00:00+00:00", "Coinbase", "Buy", "100", "5"),
                _Out("o1", "2024-02-01T00:00:00+00:00", "Coinbase", "200", "1.00000000000003"),
                _PURCHASE_AFTER_THE_SWITCH,
            ]
        )
        allocation = computed_data.opening_allocation
        assert allocation is not None
        self.assertEqual(_exact(allocation.opening_balance), Decimal("4.99999999999997"))
        self.assertEqual(_exact(allocation.unused_crypto), Decimal("5"))
        self.assertEqual(_exact(allocation.allocated_crypto), Decimal("5"))
        self.assertEqual(_exact(allocation.allocated_cost_basis), _exact(allocation.unused_cost_basis))


if __name__ == "__main__":
    unittest.main()
