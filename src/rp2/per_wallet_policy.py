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

from datetime import datetime
from typing import List, NamedTuple, Optional

from rp2.abstract_accounting_method import AbstractAccountingMethod, AbstractFeatureBasedAccountingMethod
from rp2.abstract_country import AbstractCountry
from rp2.account import Account
from rp2.rp2_error import RP2TypeError, RP2ValueError


# The rule that assigns the lots not yet used at the switch to the wallets: the lots are sorted with allocation_method and the wallets are
# filled in wallet_order, each up to the units it holds then (see UnusedBasisAllocator). is_automatic is True if the country chose the rule
# because none was needed or configured (e.g. in the US, when only one wallet holds units).
class AllocationRule(NamedTuple):
    allocation_method: AbstractAccountingMethod
    wallet_order: List[Account]
    is_automatic: bool


# The tax rules of per-wallet application that a country chooses: shared code supplies the mechanics (lot matching, the allocation of the
# lots to the wallets at the switch, the reports) and asks the country for its rules. A country whose application policy allows per-wallet
# application returns one from AbstractCountry.get_per_wallet_policy() (see the US plugin): RP2 doesn't apply per-wallet application
# without it, so a country doesn't get the rules of another country by allowing per-wallet application. Each method is one rule:
class AbstractPerWalletPolicy:
    # The rule of the switch: how the lots not yet used are assigned to the wallets that hold units (funded_accounts, sorted by name), given
    # the rule configured for the asset (allocation_method and wallet_order: None and empty if not configured). The country validates the
    # configured rule and words the errors (e.g. with its legal references). Example (US): with one wallet all the lots go to it, with more
    # the configured rule is required.
    def get_allocation_rule(
        self,
        asset: str,
        switch_timestamp: datetime,
        funded_accounts: List[Account],
        allocation_method: Optional[AbstractAccountingMethod],
        wallet_order: List[Account],
    ) -> AllocationRule:
        raise NotImplementedError("Abstract function")

    # The method that orders the lots inside a wallet, for a configured accounting method. Example (US): FIFO orders them by the acquisition
    # date of their original lot, not by the date they arrived in the wallet (see get_acquisition_date_accounting_method()).
    def get_per_wallet_accounting_method(self, accounting_method: AbstractAccountingMethod) -> AbstractFeatureBasedAccountingMethod:
        raise NotImplementedError("Abstract function")


# The per-wallet rules of the country: an error if it doesn't define them, rather than the rules of another country.
def get_per_wallet_policy(country: AbstractCountry) -> AbstractPerWalletPolicy:
    policy = country.get_per_wallet_policy()
    if policy is None:
        raise RP2ValueError(
            f"Country '{country.country_iso_code}' doesn't define the rules of per-wallet application (how the lots are assigned to the "
            "wallets at the switch, and how they are ordered in a wallet): its plugin must return them from get_per_wallet_policy()"
        )
    if not isinstance(policy, AbstractPerWalletPolicy):
        raise RP2TypeError(f"Country '{country.country_iso_code}': get_per_wallet_policy() returned {policy}, which isn't an AbstractPerWalletPolicy")
    return policy
