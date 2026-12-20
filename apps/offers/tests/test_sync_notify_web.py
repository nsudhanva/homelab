from datetime import date
from typing import Any, cast

from conftest import txn
from fastapi.testclient import TestClient

from offers.catalog import Bonus, Card, Catalog, MerchantType, Rewards
from offers.config import Settings
from offers.models import Account, AIDecision, Candidate, OverrideStatus
from offers.notify import notify
from offers.source import Snapshot
from offers.store import MIGRATIONS, Store
from offers.sync import sync
from offers.web import account_out, create_app, month_list


def TODAY() -> date:
    return date(2026, 11, 5)


class FakeMatcher:
    model = "test-model"

    def __init__(self, decision: AIDecision | None) -> None:
        self.decision = decision
        self.calls: list[str] = []

    def decide(self, candidate: Candidate, offer, card) -> AIDecision | None:
        self.calls.append(candidate.txn.id)
        return self.decision


class FakeSender:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send(self, text: str) -> bool:
        self.messages.append(text)
        return True


def _snapshot(accounts: list[Account]) -> Snapshot:
    return Snapshot(
        accounts,
        [
            txn("t1", "a-gold", date(2026, 11, 2), -12, "Coffee Co"),
            txn("t2", "a-gold", date(2026, 11, 3), -30, "DD *DeliveryDash Thai"),
            txn("t3", "a-gold", date(2026, 11, 4), 13.99, "Streaming Service"),
        ],
    )


def test_sync_asks_ai_once_and_caches(store, catalog, settings, accounts) -> None:
    matcher = FakeMatcher(AIDecision(True, 0.9, "restaurant order"))
    today = date(2026, 11, 5)
    sync(store, catalog, settings, _snapshot(accounts), today, matcher, None)
    sync(store, catalog, settings, _snapshot(accounts), today, matcher, None)
    assert matcher.calls == ["t2"]
    assert {e.offer_id for e in store.evidence()} == {"gold-coffee", "gold-delivery"}


def test_sync_without_ai_leaves_candidates_undecided(store, catalog, settings, accounts) -> None:
    message = sync(store, catalog, settings, _snapshot(accounts), date(2026, 11, 5), None, None)
    assert "1 undecided" in message
    assert not store.review()
    assert "gold-delivery" not in {e.offer_id for e in store.evidence()}


def test_notifications_are_sent_once(store, catalog, settings, accounts) -> None:
    sender = FakeSender()
    snapshot = _snapshot(accounts)
    snapshot.transactions.append(txn("fresh", "a-other", date(2026, 11, 26), -3, "Grocer"))
    sync(store, catalog, settings, snapshot, date(2026, 11, 27), None, sender)
    assert any("end soon" in m and "Ride cash" in m for m in sender.messages)
    assert not any("review" in m for m in sender.messages)
    count = len(sender.messages)
    assert notify(store, catalog, settings, date(2026, 11, 28), sender) == []
    assert len(sender.messages) == count


def test_monthly_summary(store, catalog, settings, accounts) -> None:
    snapshot = _snapshot(accounts)
    snapshot.transactions.append(txn("fresh", "a-other", date(2026, 11, 30), -3, "Grocer"))
    sync(store, catalog, settings, snapshot, date(2026, 11, 5), None, None)
    sender = FakeSender()
    sent = notify(store, catalog, settings, date(2026, 12, 1), sender)
    assert "summary:2026-11" in sent
    summary = next(m for m in sender.messages if "Offers in November 2026" in m)
    assert "Ride cash" in summary


def test_store_reopens_without_migrating_again(settings: Settings) -> None:
    Store(settings.db_path).close()
    s = Store(settings.db_path)
    assert s.conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    s.close()


def test_api_and_actions(store, catalog: Catalog, settings, accounts, tmp_path) -> None:
    matcher = FakeMatcher(AIDecision(True, 0.5, "maybe a restaurant"))
    sync(store, catalog, settings, _snapshot(accounts), date(2026, 11, 5), matcher, None)
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<div id=root></div>")
    client = TestClient(create_app(settings, catalog, web_dist=dist, clock=TODAY))
    assert client.get("/healthz").text == "ok"
    assert client.get("/review").text == "<div id=root></div>"
    assert client.get("/api/nope").status_code == 404

    grid = client.get("/api/tracker").json()
    gold = next(c for c in grid["cards"] if c["account"]["id"] == "a-gold")
    assert gold["card_id"] == "gold"
    coffee = next(r for r in gold["rows"] if r["offer_id"] == "gold-coffee")
    assert {c["month"]: c["state"] for c in coffee["cells"]}["2026-11"] == "pending"
    assert [(t["id"], t["account"]["id"]) for t in grid["unlinked"]] == [("t3", "a-gold")]

    detail = client.get("/api/offers/gold-coffee/a-gold").json()
    assert detail["history"][0]["evidence"][0]["txn"]["payee"] == "Coffee Co"
    assert client.get("/api/offers/nope/a-gold").status_code == 404

    items = client.get("/api/review").json()
    assert [(i["txn"]["id"], i["offer_id"], i["ai_match"]) for i in items] == [
        ("t2", "gold-delivery", True)
    ]
    assert "gold-delivery" in {e.offer_id for e in store.evidence()}
    resp = client.post(
        "/api/review", json={"txn_id": "t2", "offer_id": "gold-delivery", "match": False}
    )
    assert resp.status_code == 204
    assert store.user_decisions() == {("t2", "gold-delivery"): False}
    assert client.get("/api/review").json() == []
    assert "gold-delivery" not in {e.offer_id for e in store.evidence()}

    body = {
        "offer_id": "gold-rides",
        "account_id": "a-gold",
        "period_start": "2026-11-01",
        "status": "used",
    }
    assert client.post("/api/override", json=body).status_code == 204
    assert store.overrides() == {("gold-rides", "a-gold", date(2026, 11, 1)): OverrideStatus.USED}
    assert client.post("/api/override", json={**body, "status": None}).status_code == 204
    assert store.overrides() == {}
    # gold-rides has one use, so a partial mark is refused
    assert client.post("/api/override", json={**body, "uses": 1}).status_code == 422
    assert (
        client.post("/api/override", json={**body, "status": "ignored", "uses": 1}).status_code
        == 422
    )


def test_store_keeps_partial_mark_uses(store) -> None:
    store.set_override("o", "a", date(2026, 1, 1), OverrideStatus.USED, 1)
    store.set_override("p", "a", date(2026, 1, 1), OverrideStatus.USED)
    assert store.override_uses() == {("o", "a", date(2026, 1, 1)): 1}
    assert set(store.overrides()) == {("o", "a", date(2026, 1, 1)), ("p", "a", date(2026, 1, 1))}


def test_account_display_fields() -> None:
    out = account_out(Account("x", "[Pat] Example Card (1234)"))
    assert (out.holder, out.last4) == ("Pat", "1234")
    plain = account_out(Account("y", "Example Card"))
    assert (plain.holder, plain.last4) == (None, None)


def test_month_list() -> None:
    assert month_list(date(2026, 11, 20), date(2027, 2, 1)) == [
        "2026-11",
        "2026-12",
        "2027-01",
        "2027-02",
    ]


def test_tracker_grid(store, catalog, settings, accounts) -> None:
    txns = [
        txn("a", "a-gold", date(2026, 9, 3), -12, "Coffee Co"),
        txn("b", "a-gold", date(2026, 9, 4), 7, "Coffee Co"),
        txn("c", "a-other", date(2026, 10, 4), -9, "Rides"),
        txn("d", "a-gold", date(2026, 11, 2), -3, "Grocer"),
    ]
    sync(store, catalog, settings, Snapshot(accounts, txns), date(2026, 11, 5), None, None)
    client = TestClient(
        create_app(settings, catalog, web_dist=settings.db_path.parent / "none", clock=TODAY)
    )
    grid = client.get("/api/tracker").json()
    assert grid["months"] == ["2026-09", "2026-10", "2026-11"]
    gold = next(c for c in grid["cards"] if c["card_id"] == "gold")
    coffee = next(r for r in gold["rows"] if r["offer_id"] == "gold-coffee")
    assert [c["state"] for c in coffee["cells"]] == ["credited", "unused", "unused"]
    assert coffee["cells"][-1]["current"] and coffee["cells"][-1]["days_left"] == 26
    travel = next(r for r in gold["rows"] if r["offer_id"] == "gold-travel")
    assert [c["span"] for c in travel["cells"]] == [3]
    rides = next(r for r in gold["rows"] if r["offer_id"] == "gold-rides")
    assert rides["in_app"] and rides["cells"][1]["state"] == "used"
    body = {"offer_id": "gold-coffee", "account_id": "a-gold", "period_start": "2026-11-01"}
    assert client.post("/api/override", json={**body, "status": "used"}).status_code == 204
    grid = client.get("/api/tracker").json()
    gold = next(c for c in grid["cards"] if c["card_id"] == "gold")
    cell = next(r for r in gold["rows"] if r["offer_id"] == "gold-coffee")["cells"][-1]
    assert (cell["state"], cell["override"]) == ("used", "used")
    assert grid["current"]["month"] == "2026-11"
    assert grid["latest_txn"] == "2026-11-02"


def test_one_ai_failure_does_not_stop_the_queue(store, catalog, settings, accounts) -> None:
    class Flaky(FakeMatcher):
        def decide(self, candidate, offer, card):
            self.calls.append(candidate.txn.id)
            return None if candidate.txn.id == "new" else AIDecision(True, 0.9, "ok")

    snapshot = Snapshot(
        accounts,
        [
            txn("old", "a-gold", date(2026, 10, 3), -30, "DD *DeliveryDash Thai"),
            txn("new", "a-gold", date(2026, 11, 3), -30, "DD *DeliveryDash Noodles"),
        ],
    )
    matcher = Flaky(None)
    sync(store, catalog, settings, snapshot, date(2026, 11, 5), matcher, None)
    assert matcher.calls == ["new", "old"]
    assert [k[0] for k in store.ai_decisions()] == ["old"]


def test_stale_data_sends_one_warning_and_no_reminders(store, catalog, settings, accounts) -> None:
    sender = FakeSender()
    sync(store, catalog, settings, _snapshot(accounts), date(2026, 11, 28), None, sender)
    assert (
        len(sender.messages) == 1 and "no new transactions since November 4" in sender.messages[0]
    )
    assert notify(store, catalog, settings, date(2026, 11, 29), sender) == []


def test_offer_page_shows_every_version(store, catalog, settings, accounts) -> None:
    newer = catalog.offer("gold-coffee").model_copy(  # type: ignore[union-attr]
        update={"id": "gold-coffee-v2", "valid_from": date(2026, 11, 1)}
    )
    older = catalog.offer("gold-coffee").model_copy(  # type: ignore[union-attr]
        update={"valid_to": date(2026, 10, 31)}
    )
    offers = (*(o for o in catalog.offers if o.id != "gold-coffee"), older, newer)
    two = Catalog(cards=catalog.cards, offers=offers)
    snapshot = Snapshot(accounts, [txn("a", "a-gold", date(2026, 10, 3), -12, "Coffee Co")])
    sync(store, two, settings, snapshot, date(2026, 11, 5), None, None)
    client = TestClient(
        create_app(settings, two, web_dist=settings.db_path.parent / "none", clock=TODAY)
    )
    detail = client.get("/api/offers/gold-coffee-v2/a-gold").json()
    assert [h["status"]["offer_id"] for h in detail["history"]] == ["gold-coffee-v2", "gold-coffee"]


def test_summary_waits_for_current_data(store, catalog, settings, accounts) -> None:
    stale = _snapshot(accounts)
    sync(store, catalog, settings, stale, date(2026, 12, 2), None, None)
    sender = FakeSender()
    assert "summary:2026-11" not in notify(store, catalog, settings, date(2026, 12, 2), sender)
    fresh = _snapshot(accounts)
    fresh.transactions.append(txn("late", "a-other", date(2026, 12, 8), -3, "Grocer"))
    sync(store, catalog, settings, fresh, date(2026, 12, 9), None, None)
    assert "summary:2026-11" in notify(store, catalog, settings, date(2026, 12, 9), sender)


def test_activation_reminder_is_sent_with_stale_data(store, catalog, settings, accounts) -> None:
    sync(store, catalog, settings, _snapshot(accounts), date(2027, 1, 2), None, None)
    sender = FakeSender()
    sent = notify(store, catalog, settings, date(2027, 1, 2), sender)
    assert any(k.startswith("remind:flex-activate") for k in sent)
    assert any(k.startswith("stale:") for k in sent)


def test_fee_year_and_cycles(store, catalog, settings, accounts) -> None:
    txns = [
        txn("fee", "a-gold", date(2026, 9, 11), -300, "Annual Fee"),
        txn("p", "a-gold", date(2026, 8, 20), -12, "Coffee Co"),
        txn("c", "a-gold", date(2026, 8, 21), 7, "Coffee Co"),
        txn("p2", "a-gold", date(2026, 10, 2), -12, "Coffee Co"),
        txn("c2", "a-gold", date(2026, 10, 3), 7, "Coffee Co"),
    ]
    sync(store, catalog, settings, Snapshot(accounts, txns), date(2026, 11, 5), None, None)
    client = TestClient(
        create_app(settings, catalog, web_dist=settings.db_path.parent / "none", clock=TODAY)
    )
    gold = next(c for c in client.get("/api/tracker").json()["cards"] if c["card_id"] == "gold")
    assert gold["fee"]["fee_date"] == "2026-09-11"
    assert (gold["fee"]["year_start"], gold["fee"]["year_end"]) == ("2026-09-01", "2027-09-01")
    assert gold["fee"]["year_captured"] == 7
    rows = {r["offer_id"]: r for r in gold["rows"]}
    assert rows["gold-coffee"]["cycle"].startswith("Calendar month")
    assert rows["gold-coffee"]["next_reset"] == "2026-12-01"
    assert "Resets in September" in rows["gold-travel"]["cycle"]
    assert "annual fee posted" in rows["gold-travel"]["cycle"]
    detail = client.get("/api/offers/gold-travel/a-gold").json()
    assert detail["cycle"] == rows["gold-travel"]["cycle"]


def test_tracker_shows_rates_totals_and_cards_without_offers(
    store, catalog, settings, accounts
) -> None:
    cards = (
        *(
            c.model_copy(
                update={
                    "rewards": Rewards(
                        currency="points",
                        program="Example points",
                        base=1,
                        bonuses=(Bonus(name="Dining", rate=4, types=(MerchantType.DINING,)),),
                    )
                }
            )
            if c.id == "gold"
            else c
            for c in catalog.cards
        ),
        Card(
            id="other",
            name="Other Card",
            issuer="Example",
            account="other card",
            rewards=Rewards(base=2),
        ),
    )
    cat = Catalog(cards=cards, offers=catalog.offers, ignore_accounts="savings")
    accts = [*accounts, Account("a-sav", "Savings"), Account("a-new", "New Card")]
    txns = [
        txn("p", "a-gold", date(2026, 9, 3), -12, "Coffee Co"),
        txn("c", "a-gold", date(2026, 9, 4), 7, "Coffee Co"),
        txn("o", "a-other", date(2026, 10, 3), -50, "Hardware"),
    ]
    sync(store, cat, settings, Snapshot(accts, txns), date(2026, 11, 5), None, None)
    client = TestClient(
        create_app(settings, cat, web_dist=settings.db_path.parent / "none", clock=TODAY)
    )
    grid = client.get("/api/tracker").json()
    by_id = {c["card_id"]: c for c in grid["cards"]}
    assert by_id["other"]["rows"] == []
    assert by_id["other"]["rewards"] == {
        "currency": "cash",
        "program": None,
        "base": 2.0,
        "rules": [],
        "note": None,
    }
    assert by_id["gold"]["rewards"]["rules"][0] == {
        "name": "Dining",
        "rate": 4.0,
        "detail": "dining",
    }
    assert by_id["gold"]["total"] == {"captured": 7.0, "since": "2026-09-03", "months": 3}
    assert grid["captured_total"] == 7.0
    assert grid["unmatched_accounts"] == ["New Card"]


def test_rates_show_only_current_bonuses(store, catalog, settings, accounts) -> None:
    old = Bonus(name="Old", rate=5, valid_to=date(2026, 9, 30), note="ended")
    now = Bonus(name="Now", rate=5, valid_from=date(2026, 10, 1), note="current")
    cards = tuple(
        c.model_copy(update={"rewards": Rewards(base=1, bonuses=(old, now))})
        if c.id == "gold"
        else c
        for c in catalog.cards
    )
    cat = Catalog(cards=cards, offers=catalog.offers)
    sync(store, cat, settings, Snapshot(accounts, []), date(2026, 11, 5), None, None)
    client = TestClient(
        create_app(settings, cat, web_dist=settings.db_path.parent / "none", clock=TODAY)
    )
    gold = next(c for c in client.get("/api/tracker").json()["cards"] if c["card_id"] == "gold")
    assert [r["name"] for r in gold["rewards"]["rules"]] == ["Now"]


def test_bank_sync_failure_is_reported_and_alerted_once(store, catalog, settings, accounts) -> None:
    sender = FakeSender()
    snapshot = _snapshot(accounts)
    failed = Snapshot(snapshot.accounts, snapshot.transactions, ("Stock Plan",))
    message = sync(store, catalog, settings, failed, date(2026, 11, 5), None, sender)
    assert message.endswith("bank sync failed for Stock Plan")
    alerts = [m for m in sender.messages if "bank sync failed" in m]
    assert len(alerts) == 1 and "Stock Plan" in alerts[0]
    sync(store, catalog, settings, failed, date(2026, 11, 5), None, sender)
    assert len([m for m in sender.messages if "bank sync failed" in m]) == 1


class FakeAccount:
    def __init__(self, name: str, fails: bool) -> None:
        self.id = self.name = name
        self.account_sync_source = "simplefin"
        self.account_id = f"remote-{name}"
        self.fails = fails


class FakeSession:
    def __init__(self) -> None:
        self.rollbacks = 0

    def rollback(self) -> None:
        self.rollbacks += 1


class FakeActual:
    def __init__(self, accounts: list[FakeAccount]) -> None:
        self.accounts = accounts
        self.session = FakeSession()
        self.committed: list[str] = []
        self._current: FakeAccount | None = None

    def run_bank_sync(self, account: FakeAccount) -> list[object]:
        self._current = account
        if account.fails:
            raise RuntimeError("ACCOUNT_NEEDS_ATTENTION")
        return [object()]

    def commit(self) -> None:
        assert self._current is not None
        self.committed.append(self._current.name)


def test_one_failing_account_does_not_block_the_others(monkeypatch) -> None:
    from offers import source

    fake = FakeActual(
        [FakeAccount("Card", False), FakeAccount("Stock Plan", True), FakeAccount("Bank", False)]
    )
    monkeypatch.setattr(source.q, "get_accounts", lambda session: fake.accounts)
    assert source.bank_sync(cast(Any, fake)) == ("Stock Plan",)
    assert fake.committed == ["Card", "Bank"]
    assert fake.session.rollbacks == 1


def test_reminder_lead_grows_with_the_period(settings) -> None:
    from offers.notify import lead_days
    from offers.periods import Period

    assert lead_days(Period.MONTHLY, settings) == settings.reminder_days
    assert lead_days(Period.QUARTERLY, settings) == 14
    assert lead_days(Period.SEMIANNUAL, settings) == 30
    assert lead_days(Period.CARDMEMBER_YEAR, settings) == 30


def test_source_description_combines_imported_description_and_notes() -> None:
    from offers.source import _description

    assert _description("DoorDash", "DD *DOORDASH CVS") == "DoorDash · DD *DOORDASH CVS"
    assert _description("Costco", "costco") == "Costco"
    assert _description(None, "DD *DOORDASH APNABAZAR") == "DD *DOORDASH APNABAZAR"
    assert _description("", None) == ""
