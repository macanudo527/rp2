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
from typing import Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from rp2.abstract_country import AbstractCountry, ExchangeCostTreatment
from rp2.abstract_transaction import AbstractTransaction
from rp2.entry_types import ExchangeLink, TransactionType
from rp2.in_transaction import InTransaction
from rp2.input_data import InputData
from rp2.out_transaction import OutTransaction
from rp2.rp2_decimal import ZERO, RP2Decimal
from rp2.rp2_error import RP2RuntimeError, RP2ValueError
from rp2.transaction_set import TransactionSet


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


# The input data with the treatment that the country gives to the costs of the linked exchanges (see
# AbstractCountry.get_exchange_cost_treatment()), for the assets of asset_2_input_data, which has the sheets of all the assets. With
# ExchangeCostTreatment.DISPOSITION on the tax date of an exchange, its costs reduce the amount realized of its sale and aren't part of the
# cost basis of its purchase. The costs are:
# - the fees in the cost basis of the purchase: its cash fee (fiat_fee), or the value of its crypto fee;
# - the cash fee of the sale: a fiat_fee without crypto_fee (a crypto fee of the sale is already deducted: its units are part of the
#   disposal, whose amount realized is fiat_out_no_fee);
# - the value of the FEE rows linked to the sale, in any asset.
# The purchase is replaced by a copy without fees, the sale by a copy with the costs (see OutTransaction.fiat_exchange_costs), and each fee by
# a copy, each with a note. Units paid as a fee are still a disposal, with their gain or loss. Example: 30 ETH worth $300 exchanged for 1 BTC
# worth $300, with a crypto fee of 0.0001 BTC worth $0.03 paid with BTC held before and a FEE row of 2 USDC: the costs are $2.03, the sale of
# the ETH has an amount realized of $297.97, the BTC received has a cost basis of $300 (instead of $300.03), and the BTC and the USDC paid as
# fees are disposals. With ExchangeCostTreatment.ACQUISITION, an exchange keeps the treatment it has without the link: the input data doesn't
# change.
def apply_linked_exchanges(
    country: AbstractCountry, asset_2_input_data: Mapping[str, InputData], linked_exchanges: Sequence[LinkedExchange]
) -> Dict[str, InputData]:
    currency: str = country.currency_iso_code.upper()
    # The transactions to replace, by id(): transactions compare equal by row, and rows of different sheets can have the same number.
    replacements: Dict[int, AbstractTransaction] = {}
    for exchange in linked_exchanges:
        sale: OutTransaction = exchange.sale
        purchase: InTransaction = exchange.purchase
        if country.get_exchange_cost_treatment(sale.tax_date) != ExchangeCostTreatment.DISPOSITION:
            continue
        # The fee-only out-transaction that models the crypto fee of the purchase is among the fees of the exchange: its value is in the fees
        # of the purchase, so it's left out of the linked fees, to count it once.
        purchase_fees: RP2Decimal = max(purchase.fiat_in_with_fee - purchase.fiat_in_no_fee, ZERO)
        sale_cash_fee: RP2Decimal = sale.fiat_fee if sale.crypto_fee == ZERO else ZERO
        linked_fees: List[OutTransaction] = [fee for fee in exchange.fees if not _is_crypto_fee_of(fee, purchase)]
        costs: RP2Decimal = purchase_fees + sale_cash_fee
        parts: List[str] = []
        if purchase_fees > ZERO:
            parts.append(f"{_format(purchase_fees, currency)} of fees of the purchase")
        if sale_cash_fee > ZERO:
            parts.append(f"{_format(sale_cash_fee, currency)} of cash fee of this sale")
        for fee in linked_fees:
            costs += fee.fiat_fee
            parts.append(f"{_format(fee.fiat_fee, currency)} of {fee.crypto_fee.normalize():f} {fee.asset} paid as a fee in {_describe(fee)}")
        if costs == ZERO:
            continue
        if costs > sale.fiat_out_no_fee:
            raise RP2ValueError(
                f"The costs of the exchange of {_describe(sale)} with {_describe(purchase)} ({', '.join(parts)}) are more than the value of the "
                f"sale ({_format(sale.fiat_out_no_fee, currency)}): RP2 doesn't support an amount realized below zero. Check the fees of the exchange"
            )
        replacements[id(sale)] = _copy_out_transaction(
            sale,
            f"The costs of its exchange with {_describe(purchase)} reduce its amount realized by {_format(costs, currency)}: {', '.join(parts)}",
            costs,
        )
        if purchase_fees > ZERO:
            replacements[id(purchase)] = _get_purchase_without_fees(
                purchase,
                f"Its fees ({_format(purchase_fees, currency)}) are costs of its exchange with {_describe(sale)}: they reduce the amount realized "
                "of that sale and aren't part of the cost basis of this purchase",
            )
        for fee in exchange.fees:
            replacements[id(fee)] = _copy_out_transaction(
                fee,
                f"Its value ({_format(fee.fiat_fee, currency)}) is a cost of the exchange of {_describe(sale)} with {_describe(purchase)}: it reduces "
                "the amount realized of that sale. Its units are a disposal, with their gain or loss",
            )
    return {asset: _replace_transactions(input_data, replacements) for asset, input_data in asset_2_input_data.items()}


# True if fee is the fee-only out-transaction that models the crypto fee of purchase (see ods_parser.py): an artificial row (negative), in
# the asset of the purchase, with its unique id.
def _is_crypto_fee_of(fee: OutTransaction, purchase: InTransaction) -> bool:
    return fee.row < 0 and fee.asset == purchase.asset and fee.unique_id == purchase.unique_id


# An amount of fiat in the notes, e.g. "2.03 USD".
def _format(amount: RP2Decimal, currency: str) -> str:
    return f"{amount.normalize():f} {currency}"


# A copy of purchase whose cost basis is the value of the units received, without fees, with the given note.
def _get_purchase_without_fees(purchase: InTransaction, note: str) -> InTransaction:
    return InTransaction(
        configuration=purchase.configuration,
        timestamp=f"{purchase.timestamp}",
        asset=purchase.asset,
        exchange=purchase.exchange,
        holder=purchase.holder,
        transaction_type=purchase.transaction_type.name,
        spot_price=purchase.spot_price,
        crypto_in=purchase.crypto_in,
        fiat_in_no_fee=purchase.fiat_in_no_fee,
        fiat_in_with_fee=purchase.fiat_in_no_fee,
        row=purchase.row,
        unique_id=purchase.unique_id,
        notes=_add_note(purchase.notes, note),
        exchange_out_asset=purchase.exchange_link.asset if purchase.exchange_link else None,
        exchange_out_unique_id=purchase.exchange_link.unique_id if purchase.exchange_link else None,
    )


# A copy of an out-transaction (a sale or a fee of an exchange), with the given note and, for a sale, the costs of its exchange. A fee has no
# units out besides the fee, so its value out is left to the constructor (zero).
def _copy_out_transaction(out_transaction: OutTransaction, note: str, fiat_exchange_costs: Optional[RP2Decimal] = None) -> OutTransaction:
    is_fee: bool = out_transaction.transaction_type == TransactionType.FEE
    return OutTransaction(
        configuration=out_transaction.configuration,
        timestamp=f"{out_transaction.timestamp}",
        asset=out_transaction.asset,
        exchange=out_transaction.exchange,
        holder=out_transaction.holder,
        transaction_type=out_transaction.transaction_type.name,
        spot_price=out_transaction.spot_price,
        crypto_out_no_fee=out_transaction.crypto_out_no_fee,
        crypto_fee=out_transaction.crypto_fee,
        crypto_out_with_fee=out_transaction.crypto_out_with_fee,
        fiat_out_no_fee=None if is_fee else out_transaction.fiat_out_no_fee,
        fiat_fee=out_transaction.fiat_fee,
        row=out_transaction.row,
        unique_id=out_transaction.unique_id,
        notes=_add_note(out_transaction.notes, note),
        exchange_out_asset=out_transaction.exchange_link.asset if out_transaction.exchange_link else None,
        exchange_out_unique_id=out_transaction.exchange_link.unique_id if out_transaction.exchange_link else None,
        withholding=out_transaction.withholding.name if out_transaction.withholding else None,
        fiat_exchange_costs=fiat_exchange_costs,
    )


def _add_note(notes: str, note: str) -> str:
    return f"{notes}; {note}" if notes else note


# The input data with the given transactions replaced (by id()), or the same input data if it has none of them. The input data is as read:
# the actual amounts of in-transactions are computed later.
def _replace_transactions(input_data: InputData, replacements: Mapping[int, AbstractTransaction]) -> InputData:
    transaction_sets: Tuple[TransactionSet, TransactionSet, TransactionSet] = (
        input_data.unfiltered_in_transaction_set,
        input_data.unfiltered_out_transaction_set,
        input_data.unfiltered_intra_transaction_set,
    )
    if not any(id(transaction) in replacements for transaction_set in transaction_sets for transaction in transaction_set):
        return input_data
    if input_data.in_transaction_2_actual_amount:
        raise RP2RuntimeError(f"Internal error: the {input_data.asset} input data already has actual amounts")
    new_transaction_sets: List[TransactionSet] = []
    for transaction_set in transaction_sets:
        new_transaction_set: TransactionSet = TransactionSet(
            transaction_set.configuration, transaction_set.entry_set_type.name, input_data.asset, transaction_set.from_date, transaction_set.to_date
        )
        for transaction in transaction_set:
            new_transaction_set.add_entry(replacements.get(id(transaction), transaction))
        new_transaction_sets.append(new_transaction_set)
    return InputData(
        input_data.asset,
        new_transaction_sets[0],
        new_transaction_sets[1],
        new_transaction_sets[2],
        from_date=input_data.from_date,
        to_date=input_data.to_date,
    )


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
