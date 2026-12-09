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
from typing import Dict, List, Mapping, NamedTuple, Tuple

from rp2.abstract_transaction import AbstractTransaction
from rp2.entry_types import ExchangeLink, TransactionType
from rp2.in_transaction import InTransaction
from rp2.input_data import InputData
from rp2.out_transaction import OutTransaction
from rp2.rp2_error import RP2ValueError


# A crypto-to-crypto exchange whose rows are linked in the input (R07 of the second review of eprbell/rp2#155). Without links, an exchange is
# a sale of the asset given (an OUT row of type SELL in its sheet) and a purchase of the asset received (an IN row of type BUY in its sheet),
# which RP2 can't tell from an unrelated sale and purchase. The purchase links to the sale with its exchange_out_asset and
# exchange_out_unique_id fields: the asset and the unique id of the sale. Fees paid in any asset to effect the exchange (OUT rows of type FEE)
# can link to the sale the same way, and the withholding field of the purchase says that the broker withheld its crypto_fee units from the
# units received, as a service fee or as backup withholding. Example: on Coinbase, 30 ETH exchanged for 1 BTC, of which the broker withheld
# 0.001 BTC as a service fee: the ETH sheet has the sale (a SELL of 30 ETH with unique id x7), and the BTC sheet has the purchase (a BUY of 1
# BTC with crypto_fee 0.001, exchange_out_asset ETH, exchange_out_unique_id x7 and withholding service_fee).
# The country decides what a link changes in the tax computation (see AbstractCountry). The fees of an exchange include the crypto fee of its
# purchase, which the input parser models as a fee-only out-transaction linked to the sale, with the withholding of the purchase, if any.
class LinkedExchange(NamedTuple):
    sale: OutTransaction
    purchase: InTransaction
    fees: Tuple[OutTransaction, ...]


# The linked exchanges of the input: asset_2_input_data must have the sheets of all the assets, so that each side of a link is found. The links
# must be consistent, or RP2 stops with an error that names the rows:
# - a link refers to exactly one OUT row of type SELL, in the sheet of the given asset, with the given unique id;
# - the rows of an exchange (sale, purchase and fees) have the same timestamp, exchange and holder;
# - a sale is linked by one purchase at most, and fees link only to sales that a purchase links to.
def resolve_linked_exchanges(asset_2_input_data: Mapping[str, InputData]) -> List[LinkedExchange]:
    link_2_purchase: Dict[ExchangeLink, InTransaction] = {}
    link_2_fees: Dict[ExchangeLink, List[OutTransaction]] = {}
    link_2_sale: Dict[ExchangeLink, OutTransaction] = {}
    for asset in sorted(asset_2_input_data):
        input_data: InputData = asset_2_input_data[asset]
        for in_transaction in input_data.unfiltered_in_transaction_set:
            if not isinstance(in_transaction, InTransaction) or in_transaction.exchange_link is None:
                continue
            link: ExchangeLink = in_transaction.exchange_link
            link_2_sale[link] = _get_sale(asset_2_input_data, link, in_transaction)
            if link in link_2_purchase:
                raise RP2ValueError(
                    f"{_describe(link_2_purchase[link])} and {_describe(in_transaction)} are both linked to {_describe(link_2_sale[link])}: "
                    "the sale of an exchange has one purchase"
                )
            link_2_purchase[link] = in_transaction
        for out_transaction in input_data.unfiltered_out_transaction_set:
            if not isinstance(out_transaction, OutTransaction) or out_transaction.exchange_link is None:
                continue
            link = out_transaction.exchange_link
            link_2_sale[link] = _get_sale(asset_2_input_data, link, out_transaction)
            link_2_fees.setdefault(link, []).append(out_transaction)
    for link, fees in link_2_fees.items():
        if link not in link_2_purchase:
            raise RP2ValueError(
                f"{_describe(fees[0])} is linked to {_describe(link_2_sale[link])}, which no purchase is linked to: a fee can be linked only to "
                "the sale of an exchange whose purchase is linked to it too"
            )
    result: List[LinkedExchange] = [LinkedExchange(link_2_sale[link], purchase, tuple(link_2_fees.get(link, []))) for link, purchase in link_2_purchase.items()]
    result.sort(key=_get_exchange_order)
    return result


# Exchanges are listed by timestamp, then by sale (asset and unique id).
def _get_exchange_order(exchange: LinkedExchange) -> Tuple[datetime, str, str]:
    return (exchange.sale.timestamp, exchange.sale.asset, exchange.sale.unique_id)


# The sale that a row links to, which must be the only OUT row of type SELL with the unique id of the link in the sheet of its asset, with the
# same timestamp, exchange and holder as the row.
def _get_sale(asset_2_input_data: Mapping[str, InputData], link: ExchangeLink, transaction: AbstractTransaction) -> OutTransaction:
    if link.asset not in asset_2_input_data:
        raise RP2ValueError(f"{_describe(transaction)} is linked to the sale {link}, but the {link.asset} sheet wasn't read")
    rows: List[OutTransaction] = [
        out_transaction
        for out_transaction in asset_2_input_data[link.asset].unfiltered_out_transaction_set
        if isinstance(out_transaction, OutTransaction) and out_transaction.row > 0 and out_transaction.unique_id == link.unique_id
    ]
    sales: List[OutTransaction] = [row for row in rows if row.transaction_type == TransactionType.SELL]
    if not sales:
        other_rows: str = f": {', '.join(_describe(row) for row in rows)} has it, but isn't a SELL" if rows else ""
        raise RP2ValueError(
            f"{_describe(transaction)} is linked to the sale {link}, but the {link.asset} sheet has no OUT row of type SELL with unique id "
            f"{link.unique_id}{other_rows}"
        )
    if len(sales) > 1:
        raise RP2ValueError(
            f"{_describe(transaction)} is linked to the sale {link}, but more than one OUT row of type SELL of the {link.asset} sheet has unique id "
            f"{link.unique_id} ({', '.join(_describe(sale) for sale in sales)}): the link is ambiguous"
        )
    sale: OutTransaction = sales[0]
    if (transaction.timestamp, _get_account(transaction)) != (sale.timestamp, (sale.exchange, sale.holder)):
        raise RP2ValueError(
            f"{_describe(transaction)} ({transaction.timestamp}, {'/'.join(_get_account(transaction))}) is linked to {_describe(sale)} "
            f"({sale.timestamp}, {sale.exchange}/{sale.holder}): the rows of an exchange must have the same timestamp, exchange and holder"
        )
    return sale


def _get_account(transaction: AbstractTransaction) -> Tuple[str, str]:
    if isinstance(transaction, (InTransaction, OutTransaction)):
        return (transaction.exchange, transaction.holder)
    raise RP2ValueError(f"Internal error: {transaction} can't be part of an exchange")


# A row in the errors, e.g. "row 7 of the BTC sheet (unique id x7)". The fee-only out-transaction that models the crypto fee of a purchase
# has no row of its own: it's named after the purchase.
def _describe(transaction: AbstractTransaction) -> str:
    unique_id: str = f" (unique id {transaction.unique_id})" if transaction.unique_id else ""
    if transaction.row > 0:
        return f"row {transaction.row} of the {transaction.asset} sheet{unique_id}"
    return f"the crypto fee of the {transaction.asset} purchase{unique_id}"
