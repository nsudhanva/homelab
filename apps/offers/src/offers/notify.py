"""Telegram reminders. Each message has a key, and the store records sent keys, so a daily run
never sends the same reminder twice."""

import html
import logging
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Protocol

import httpx

from offers.catalog import Catalog
from offers.config import Settings
from offers.models import State
from offers.periods import Period
from offers.store import Store
from offers.views import all_statuses, dollars

logger = logging.getLogger(__name__)

STALE_DAYS = 4


class Sender(Protocol):
    def send(self, text: str) -> bool: ...


class Telegram:
    def __init__(self, bot_token: str, chat_id: str, client: httpx.Client | None = None) -> None:
        self.url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        self.chat_id = chat_id
        self.client = client or httpx.Client(timeout=10)

    def send(self, text: str) -> bool:
        try:
            resp = self.client.post(
                self.url,
                json={
                    "chat_id": self.chat_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
            )
            resp.raise_for_status()
            return True
        except httpx.HTTPError as exc:
            logger.error("Telegram send failed: %s", type(exc).__name__)
            return False


LONG_LEAD_DAYS = {Period.QUARTERLY: 14}


def lead_days(period: Period, settings: Settings) -> int:
    """Days before the end of a period that its reminder goes out. A longer period needs more
    time to use its credit, for example a restaurant booking or a hotel stay."""
    if period is Period.MONTHLY:
        return settings.reminder_days
    return max(settings.reminder_days, LONG_LEAD_DAYS.get(period, 30))


def _label(account_name: str, offer_name: str) -> str:
    return f"{html.escape(offer_name)} <i>({html.escape(account_name)})</i>"


def notify(
    store: Store,
    catalog: Catalog,
    settings: Settings,
    today: date,
    sender: Sender,
    bank_sync_failures: Sequence[str] = (),
) -> list[str]:
    """Send the due messages. Returns the keys of the messages sent."""
    link = f'\n\n<a href="{settings.public_url}">Open the offers dashboard</a>'
    sent: list[str] = []

    if bank_sync_failures:
        key = f"bank-sync:{today.isoformat()}"
        if not store.was_sent(key):
            names = ", ".join(html.escape(n) for n in bank_sync_failures)
            text = (
                "<b>The bank sync failed</b>\n"
                f"Actual Budget did not import new transactions for {names}. Fix the connection "
                "at SimpleFIN Bridge, then run the bank sync in Actual Budget. The other "
                "accounts synced."
            )
            if sender.send(text):
                store.mark_sent(key)
                sent.append(key)

    latest = max((t.date for t in store.transactions()), default=None)
    stale = latest is None or (today - latest).days > STALE_DAYS
    rows = all_statuses(store, catalog, today)

    if stale:
        iso = today.isocalendar()
        key = f"stale:{iso.year}-W{iso.week:02d}"
        if not store.was_sent(key):
            since = latest.strftime("%B %-d") if latest else "the start"
            text = (
                f"<b>Offers has no new transactions since {since}</b>\n"
                "Run the bank sync in Actual Budget. Reminders about unused credits and the "
                "monthly summary wait until the data is current, so that they do not report "
                "used credits as unused."
            )
            if sender.send(text + link):
                store.mark_sent(key)
                sent.append(key)

    def is_due(r) -> bool:
        if not r.window.contains(today):
            return False
        if r.state is State.TO_ACTIVATE:
            return (today - r.window.start).days < settings.reminder_days
        return (
            not stale
            and r.state in (State.UNUSED, State.PARTIAL)
            and r.window.days_left(today) <= lead_days(r.instance.offer.period, settings)
        )

    fresh = []
    for r in rows:
        if not is_due(r):
            continue
        key = f"remind:{r.instance.offer.id}:{r.instance.account.id}:{r.window.start}"
        if not store.was_sent(key):
            fresh.append((key, r))
    if fresh:
        lines = ["<b>Offers that end soon</b>"]
        for _, r in sorted(fresh, key=lambda item: item[1].window.end):
            left = r.window.days_left(today)
            what = (
                "activate" if r.state is State.TO_ACTIVATE else f"{dollars(r.remaining_cents)} left"
            )
            lines.append(
                f"- {_label(r.instance.account.name, r.instance.offer.name)}: {what}, "
                f"{left} day{'s' if left != 1 else ''} to go"
            )
        if sender.send("\n".join(lines) + link):
            for key, _ in fresh:
                store.mark_sent(key)
                sent.append(key)

    last_month_end = date(today.year, today.month, 1)
    last_month = last_month_end - timedelta(days=1)
    summary_key = f"summary:{last_month:%Y-%m}"
    covered = latest is not None and latest >= last_month - timedelta(days=STALE_DAYS)
    if covered and not store.was_sent(summary_key):
        ended = [r for r in rows if r.window.end == last_month_end]
        if ended:
            captured = sum(r.captured_cents for r in ended)
            missed = [r for r in ended if r.remaining_cents > 0 and r.state is not State.PENDING]
            lines = [
                f"<b>Offers in {last_month:%B %Y}</b>",
                f"Captured: {dollars(captured)}",
                f"Missed: {dollars(sum(r.remaining_cents for r in missed))}",
            ]
            lines += [
                f"- {_label(r.instance.account.name, r.instance.offer.name)}: "
                f"{dollars(r.remaining_cents)}"
                for r in missed
            ]
            year = sum(
                r.captured_cents
                for r in rows
                if r.window.start.year == last_month.year and r.window.end <= last_month_end
            )
            lines.append(f"Captured this year: {dollars(year)}")
            if sender.send("\n".join(lines) + link):
                store.mark_sent(summary_key)
                sent.append(summary_key)
    return sent
