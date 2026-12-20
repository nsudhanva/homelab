"""Reads accounts and transactions from Actual Budget.

The only write to Actual is the optional bank sync, which imports new bank transactions
in the same way as the Sync button in Actual.
"""

import logging
from dataclasses import dataclass
from datetime import date, timedelta

import actual.queries as q
from actual import Actual

from offers.config import Settings
from offers.models import Account, Txn

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Snapshot:
    accounts: list[Account]
    transactions: list[Txn]
    bank_sync_failures: tuple[str, ...] = ()


def bank_sync(actual: Actual) -> tuple[str, ...]:
    """Run the bank sync one account at a time, and save each account that succeeds.

    A failing account rolls back only its own import. A sync of all accounts at once fails as a
    whole when one account fails, so Actual would save no account at all. Returns the names of
    the accounts that failed.
    """
    failures: list[str] = []
    imported = 0
    linked = [a for a in q.get_accounts(actual.session) if a.account_sync_source and a.account_id]
    for account in linked:
        name = account.name or account.id
        try:
            imported += len(actual.run_bank_sync(account=account))
            actual.commit()
        except Exception as exc:
            actual.session.rollback()
            logger.warning("Bank sync failed for %s: %s", name, exc)
            failures.append(name)
    logger.info(
        "Bank sync imported %d transactions; %d of %d accounts failed",
        imported,
        len(failures),
        len(linked),
    )
    return tuple(failures)


def _description(imported_description: str | None, notes: str | None) -> str:
    """Combine Actual's imported description and notes without repeating identical text.

    SimpleFIN stores the cleaned merchant name in ``imported_description`` and the raw bank
    memo (for example ``DD *DOORDASH CVS``) in ``notes``.
    """
    parts: list[str] = []
    seen: set[str] = set()
    for raw in (imported_description, notes):
        text = (raw or "").strip()
        if text and text.casefold() not in seen:
            parts.append(text)
            seen.add(text.casefold())
    return " · ".join(parts)


def fetch(settings: Settings, today: date) -> Snapshot:
    since = today - timedelta(days=settings.lookback_days) if settings.lookback_days else None
    with Actual(
        base_url=settings.actual_server_url,
        password=settings.actual_password,
        file=settings.actual_budget_name,
    ) as actual:
        failures = bank_sync(actual) if settings.bank_sync else ()

        session = actual.session
        accounts = [
            Account(a.id, a.name or a.id, bool(a.closed))
            for a in q.get_accounts(session)
            if not a.offbudget
        ]
        on_budget = {a.id for a in accounts}
        payees = {p.id: p.name or "" for p in q.get_payees(session)}
        categories = {c.id: c.name or "" for c in q.get_categories(session)}

        txns: list[Txn] = []
        for t in q.get_transactions(session, start_date=since):
            if t.acct not in on_budget or t.starting_balance_flag or t.transferred_id:
                continue
            txns.append(
                Txn(
                    id=t.id,
                    account_id=t.acct,
                    date=t.get_date(),
                    amount_cents=t.amount or 0,
                    payee=(payees.get(t.payee_id) if t.payee_id else "") or "",
                    description=_description(t.imported_description, t.notes),
                    category=(categories.get(t.category_id) if t.category_id else "") or "",
                )
            )
    logger.info("Read %d accounts and %d transactions", len(accounts), len(txns))
    return Snapshot(accounts, txns, failures)
