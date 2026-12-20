import re
from datetime import date
from pathlib import Path

from conftest import txn

from offers import engine
from offers.catalog import Catalog, Detect, Offer, Rule
from offers.engine import collect, statuses
from offers.models import Account, AIDecision, EvidenceKind, OverrideStatus, Source, State, Txn
from offers.periods import Period


def _collect(catalog: Catalog, accounts: list[Account], txns, ai=None, user=None):
    return engine.collect(
        catalog,
        accounts,
        txns,
        threshold=0.85,
        ai_decisions=ai or {},
        user_decisions=user or {},
    )


def _state(catalog, accounts, txns, evidence, offer_id, day, overrides=None):
    rows = engine.statuses(catalog, accounts, txns, evidence, overrides or {}, day, day)
    return next(r for r in rows if r.instance.offer.id == offer_id)


def test_credit_and_usage_rules(catalog: Catalog, accounts: list[Account]) -> None:
    txns = [
        txn("t1", "a-gold", date(2026, 8, 3), -12.5, "Coffee Co"),
        txn("t2", "a-gold", date(2026, 8, 6), 7, "Coffee Co"),
        txn("t3", "a-other", date(2026, 8, 7), -20, "Rides"),
        txn("t4", "a-other", date(2026, 8, 8), -9, "Coffee Co"),
        txn("t5", "a-gold", date(2026, 8, 9), 50, "Payment"),
    ]
    result = _collect(catalog, accounts, txns)
    found = {(e.offer_id, e.txn_id, e.kind) for e in result.evidence}
    assert ("gold-coffee", "t1", EvidenceKind.USAGE) in found
    assert ("gold-coffee", "t2", EvidenceKind.CREDIT) in found
    assert ("gold-rides", "t3", EvidenceKind.USAGE) in found
    assert not any(e.txn_id in ("t4", "t5") for e in result.evidence)

    day = date(2026, 8, 20)
    coffee = _state(catalog, accounts, txns, result.evidence, "gold-coffee", day)
    assert coffee.state is State.CREDITED and coffee.captured_cents == 700
    rides = _state(catalog, accounts, txns, result.evidence, "gold-rides", day)
    assert rides.state is State.USED


def test_pending_and_unused(catalog: Catalog, accounts: list[Account]) -> None:
    txns = [txn("t1", "a-gold", date(2026, 9, 3), -4, "Coffee Co")]
    result = _collect(catalog, accounts, txns)
    day = date(2026, 9, 10)
    assert _state(catalog, accounts, txns, result.evidence, "gold-coffee", day).state is (
        State.PENDING
    )
    unused = _state(catalog, accounts, txns, result.evidence, "gold-delivery", day)
    assert unused.state is State.UNUSED and unused.remaining_cents == 500


def test_ai_candidates_threshold_and_user_decision(
    catalog: Catalog, accounts: list[Account]
) -> None:
    fuzzy = txn("t1", "a-gold", date(2026, 10, 2), -30, "DD *DeliveryDash Thai Place")
    result = _collect(catalog, accounts, [fuzzy])
    assert [c.offer_id for c in result.pending_ai] == ["gold-delivery"]
    fp = result.pending_ai[0].fingerprint

    sure = {("t1", "gold-delivery", fp): AIDecision(True, 0.95, "restaurant order")}
    result = _collect(catalog, accounts, [fuzzy], ai=sure)
    assert [(e.source, e.offer_id) for e in result.evidence] == [(Source.AI, "gold-delivery")]

    unsure = {("t1", "gold-delivery", fp): AIDecision(True, 0.5, "maybe")}
    result = _collect(catalog, accounts, [fuzzy], ai=unsure)
    assert [e.source for e in result.evidence] == [Source.AI]
    assert len(result.review) == 1

    result = _collect(catalog, accounts, [fuzzy], ai=unsure, user={("t1", "gold-delivery"): True})
    assert [e.source for e in result.evidence] == [Source.MANUAL]
    result = _collect(catalog, accounts, [fuzzy], ai=sure, user={("t1", "gold-delivery"): False})
    assert not result.evidence and not result.review


def test_ai_never_overrules_a_rule(catalog: Catalog, accounts: list[Account]) -> None:
    exact = txn("t1", "a-gold", date(2026, 10, 2), -30, "DeliveryDash")
    result = _collect(catalog, accounts, [exact])
    assert [e.source for e in result.evidence] == [Source.RULE]
    assert not result.pending_ai


def test_offer_validity(catalog: Catalog, accounts: list[Account]) -> None:
    late = txn("t1", "a-gold", date(2027, 1, 5), -30, "DeliveryDash")
    assert not _collect(catalog, accounts, [late]).evidence
    rows = engine.statuses(catalog, accounts, [], [], {}, date(2027, 1, 1), date(2027, 1, 31))
    assert "gold-delivery" not in {r.instance.offer.id for r in rows}


def test_anniversary_from_fee(catalog: Catalog, accounts: list[Account]) -> None:
    txns = [
        txn("fee", "a-gold", date(2026, 3, 4), -300, "Annual Fee"),
        txn("c1", "a-gold", date(2026, 2, 10), 100, "Travel Credit"),
    ]
    assert engine.anniversaries(catalog, accounts, txns) == {"a-gold": 3}
    result = _collect(catalog, accounts, txns)
    credit = next(e for e in result.evidence if e.offer_id == "gold-travel")
    assert credit.period_start == date(2025, 3, 1)


def test_overrides_and_activation(catalog: Catalog, accounts: list[Account]) -> None:
    day = date(2026, 11, 5)
    key = ("gold-coffee", "a-gold", date(2026, 11, 1))
    used = _state(catalog, accounts, [], [], "gold-coffee", day, {key: OverrideStatus.USED})
    assert used.state is State.USED and used.captured_cents == 700
    act = _state(catalog, accounts, [], [], "flex-activate", day)
    assert act.state is State.TO_ACTIVATE and act.remaining_cents == 0
    key = ("flex-activate", "a-flex", date(2026, 10, 1))
    done = _state(catalog, accounts, [], [], "flex-activate", day, {key: OverrideStatus.USED})
    assert done.state is State.ACTIVATED


def test_unlinked_credits(catalog: Catalog, accounts: list[Account]) -> None:
    txns = [
        txn("t1", "a-gold", date(2026, 8, 6), 7, "Coffee Co"),
        txn("t2", "a-gold", date(2026, 8, 7), 13.99, "Streaming Service"),
        txn("t3", "a-gold", date(2026, 8, 8), 100, "Payment Thank You"),
        txn("t4", "a-other", date(2026, 8, 8), 5, "Refund"),
    ]
    result = _collect(catalog, accounts, txns)
    unlinked = engine.unlinked_credits(catalog, accounts, txns, result.evidence)
    assert [t.id for t in unlinked] == ["t2"]


def test_rule_match_is_not_a_candidate_for_other_offers(
    catalog: Catalog, accounts: list[Account]
) -> None:
    credit = txn("t1", "a-gold", date(2026, 8, 6), 7, "Travel Credit")
    result = _collect(catalog, accounts, [credit])
    assert [e.offer_id for e in result.evidence] == ["gold-travel"]
    assert not result.pending_ai


def test_keywords_match_whole_words(catalog: Catalog, accounts: list[Account]) -> None:
    near_miss = txn("t1", "a-gold", date(2026, 8, 6), -9, "Mydeliverydashboard")
    assert not _collect(catalog, accounts, [near_miss]).pending_ai


def test_history_starts_with_the_account_data(catalog: Catalog, accounts: list[Account]) -> None:
    txns = [txn("t1", "a-gold", date(2026, 7, 3), -4, "Grocer")]
    rows = engine.statuses(catalog, accounts, txns, [], {}, date(2026, 1, 1), date(2026, 8, 31))
    coffee = [r.window.start.month for r in rows if r.instance.offer.id == "gold-coffee"]
    assert coffee == [7, 8]


def test_multi_use_offer_is_partial_until_all_uses(
    catalog: Catalog, accounts: list[Account]
) -> None:
    offers = tuple(
        o.model_copy(update={"uses": 2}) if o.id == "gold-rides" else o for o in catalog.offers
    )
    two_uses = Catalog(cards=catalog.cards, offers=offers)
    one = [txn("t1", "a-other", date(2026, 8, 7), -20, "Rides")]
    result = _collect(two_uses, accounts, one)
    rides = _state(two_uses, accounts, one, result.evidence, "gold-rides", date(2026, 8, 20))
    assert rides.state is State.PARTIAL
    assert (rides.captured_cents, rides.remaining_cents) == (500, 500)
    both = [*one, txn("t2", "a-other", date(2026, 8, 9), -8, "Rides")]
    result = _collect(two_uses, accounts, both)
    rides = _state(two_uses, accounts, both, result.evidence, "gold-rides", date(2026, 8, 20))
    assert rides.state is State.USED and rides.captured_cents == 1000


def test_anniversary_month_fallback(catalog: Catalog, accounts: list[Account]) -> None:
    cards = tuple(
        c.model_copy(update={"anniversary_month": 7, "fee_payee": None}) if c.id == "gold" else c
        for c in catalog.cards
    )
    fallback = Catalog(cards=cards, offers=catalog.offers)
    assert engine.anniversaries(fallback, accounts, []) == {"a-gold": 7}


def _offer(**kw) -> Offer:
    base = {"id": "x", "card": "gold", "name": "X", "period": Period.MONTHLY}
    return Offer.model_validate({**base, **kw})


def test_credit_in_next_month_pays_back_the_purchase(catalog: Catalog, accounts) -> None:
    txns = [
        txn("p", "a-gold", date(2026, 1, 30), -12, "Coffee Co"),
        txn("c", "a-gold", date(2026, 2, 2), 7, "Coffee Co"),
    ]
    result = _collect(catalog, accounts, txns)
    credit = next(e for e in result.evidence if e.txn_id == "c" and e.offer_id == "gold-coffee")
    assert credit.period_start == date(2026, 1, 1)
    jan = _state(catalog, accounts, txns, result.evidence, "gold-coffee", date(2026, 1, 31))
    feb = _state(catalog, accounts, txns, result.evidence, "gold-coffee", date(2026, 2, 20))
    assert (jan.state, feb.state) == (State.CREDITED, State.UNUSED)


def test_credit_after_the_end_date_still_counts(catalog: Catalog, accounts) -> None:
    ended = _offer(
        id="promo",
        value=10,
        valid_to=date(2026, 10, 19),
        detect=Detect(credit=Rule(payee="stream"), usage=Rule(payee="stream")),
    )
    cat = Catalog(cards=catalog.cards, offers=(ended,))
    txns = [
        txn("p", "a-gold", date(2026, 10, 18), -10, "Stream"),
        txn("c", "a-gold", date(2026, 10, 21), 10, "Stream"),
    ]
    result = _collect(cat, accounts, txns)
    assert {(e.txn_id, e.period_start) for e in result.evidence} == {
        ("p", date(2026, 10, 1)),
        ("c", date(2026, 10, 1)),
    }


def test_window_stops_at_the_end_date(catalog: Catalog, accounts) -> None:
    ended = _offer(
        id="promo",
        value=40,
        period=Period.ANNUAL,
        valid_to=date(2026, 10, 19),
        detect=Detect(credit=Rule(payee="stream")),
    )
    cat = Catalog(cards=catalog.cards, offers=(ended,))
    rows = engine.statuses(cat, accounts, [], [], {}, date(2026, 1, 1), date(2026, 11, 5))
    assert rows[0].window.end == date(2026, 10, 20)
    assert not rows[0].window.contains(date(2026, 11, 5))


def test_one_credit_counts_for_one_offer(catalog: Catalog, accounts) -> None:
    a = _offer(id="a", value=250, period=Period.ANNUAL, detect=Detect(credit=Rule(payee="hotel")))
    b = _offer(id="b", value=500, period=Period.ANNUAL, detect=Detect(credit=Rule(payee="credit")))
    cat = Catalog(cards=catalog.cards, offers=(a, b))
    result = _collect(cat, accounts, [txn("c", "a-gold", date(2026, 5, 1), 250, "Hotel credit")])
    assert [e.offer_id for e in result.evidence] == ["a"]


def test_promos_take_matching_orders(catalog: Catalog, accounts) -> None:
    dash = _offer(
        id="dash",
        promos=[
            {"name": "Store", "value": 10, "payee": "via deliverydash"},
            {"name": "Store", "value": 10, "payee": "via deliverydash"},
            {"name": "Restaurant", "value": 5, "payee": "^deliverydash$"},
        ],
        detect=Detect(usage=Rule(payee="deliverydash")),
    )
    cat = Catalog(cards=catalog.cards, offers=(dash,))
    txns = [
        txn("r1", "a-gold", date(2026, 9, 16), -21, "DeliveryDash"),
        txn("r2", "a-gold", date(2026, 9, 22), -10, "DeliveryDash"),
        txn("s1", "a-gold", date(2026, 9, 24), -20, "Pharmacy via DeliveryDash"),
    ]
    result = _collect(cat, accounts, txns)
    row = _state(cat, accounts, txns, result.evidence, "dash", date(2026, 9, 25))
    assert row.state is State.PARTIAL
    assert (row.captured_cents, row.remaining_cents) == (1500, 1000)


def test_period_before_the_data_is_flagged(catalog: Catalog, accounts) -> None:
    txns = [txn("t1", "a-gold", date(2026, 7, 20), -4, "Grocer")]
    rows = engine.statuses(catalog, accounts, txns, [], {}, date(2026, 1, 1), date(2026, 8, 31))
    travel = next(r for r in rows if r.instance.offer.id == "gold-travel")
    coffee = [r for r in rows if r.instance.offer.id == "gold-coffee"]
    assert travel.data_from == date(2026, 7, 20)
    assert coffee[0].data_from == date(2026, 7, 20) and coffee[1].data_from is None


def _one_card(offers: list[dict], **card: object) -> Catalog:
    base = {"id": "c", "name": "C", "issuer": "I", "account": "card", "annual_fee": 100}
    return Catalog.model_validate({"cards": [{**base, **card}], "offers": offers})


def _run(catalog: Catalog, txns: list[Txn], today: date):
    accounts = [Account("a", "Card")]
    result = collect(catalog, accounts, txns, threshold=0.85, ai_decisions={}, user_decisions={})
    rows = statuses(catalog, accounts, txns, result.evidence, {}, min(t.date for t in txns), today)
    return result, rows


def test_credit_in_the_grace_counts_for_an_offer_without_a_usage_rule() -> None:
    catalog = _one_card(
        [
            {
                "id": "hotel",
                "card": "c",
                "name": "Hotel",
                "value": 250,
                "period": "annual",
                "valid_from": "2026-01-01",
                "valid_to": "2026-12-31",
                "detect": {"credit": {"payee": "hotel credit"}},
            }
        ]
    )
    txns = [
        Txn("x", "a", date(2026, 3, 1), -500, "Coffee", "Coffee"),
        Txn("cr", "a", date(2027, 1, 10), 25000, "Hotel Credit", "Hotel Credit"),
    ]
    result, rows = _run(catalog, txns, date(2027, 1, 15))
    assert [e.period_start for e in result.evidence] == [date(2026, 1, 1)]
    assert rows[0].state is State.CREDITED and rows[0].captured_cents == 25000


def test_authorized_user_fee_does_not_move_the_card_year() -> None:
    from offers.catalog import load_catalog

    repo = load_catalog(Path(__file__).resolve().parents[1] / "catalog.yaml")
    csr = repo.card("chase-sapphire-reserve")
    pattern = re.compile(csr.fee_payee or "", re.IGNORECASE)
    assert pattern.search("Annual Membership Fee")
    assert not pattern.search("Authorized User Annual Membership Fee")
    assert not pattern.search("Annual Membership Fee Authorized User")


def test_partial_mark_records_some_uses_and_adds_posted_credits() -> None:
    catalog = _one_card(
        [
            {
                "id": "edit",
                "card": "c",
                "name": "Edit",
                "value": 500,
                "uses": 2,
                "period": "annual",
                "detect": {"credit": {"payee": "edit credit"}},
            }
        ]
    )
    accounts = [Account("a", "Card")]
    txns = [Txn("x", "a", date(2026, 3, 1), -500, "Coffee", "Coffee")]
    key = ("edit", "a", date(2026, 1, 1))
    marks = {key: OverrideStatus.USED}

    def row(txns: list[Txn], uses: dict) -> engine.OfferStatus:
        result = collect(
            catalog, accounts, txns, threshold=0.85, ai_decisions={}, user_decisions={}
        )
        return statuses(
            catalog,
            accounts,
            txns,
            result.evidence,
            marks,
            date(2026, 1, 1),
            date(2026, 12, 19),
            uses,
        )[0]

    one = row(txns, {key: 1})
    assert one.state is State.PARTIAL and one.captured_cents == 25000
    assert row(txns, {}).state is State.USED
    credited = row([*txns, Txn("cr", "a", date(2026, 12, 20), 25000, "Edit Credit", "")], {key: 1})
    assert credited.state is State.USED and credited.captured_cents == 50000


def test_ai_and_manual_credits_count_for_one_offer_only() -> None:
    catalog = _one_card(
        [
            {
                "id": "a",
                "card": "c",
                "name": "A",
                "value": 250,
                "period": "annual",
                "detect": {"credit": {"payee": "never-matches"}, "keywords": ["stay"]},
            },
            {
                "id": "b",
                "card": "c",
                "name": "B",
                "value": 250,
                "period": "annual",
                "detect": {"credit": {"payee": "also-never"}, "keywords": ["stay"]},
            },
        ]
    )
    accounts = [Account("a", "Card")]
    credit = Txn("cr", "a", date(2026, 8, 1), 25000, "Chase Stay Credit", "")
    fp_a = catalog.offers[0].fingerprint()
    fp_b = catalog.offers[1].fingerprint()
    ai = {
        ("cr", "a", fp_a): AIDecision(True, 0.95, "matches A"),
        ("cr", "b", fp_b): AIDecision(True, 0.95, "matches B"),
    }
    res_ai = collect(
        catalog, accounts, [credit], threshold=0.85, ai_decisions=ai, user_decisions={}
    )
    assert [e.offer_id for e in res_ai.evidence] == ["a"]

    res_manual = collect(
        catalog,
        accounts,
        [credit],
        threshold=0.85,
        ai_decisions={},
        user_decisions={("cr", "a"): True, ("cr", "b"): True},
    )
    assert [e.offer_id for e in res_manual.evidence] == ["a"]


def test_captured_between_counts_posted_credits_with_partial_mark() -> None:
    from offers.views import captured_between

    catalog = _one_card(
        [
            {
                "id": "edit",
                "card": "c",
                "name": "Edit",
                "value": 500,
                "uses": 2,
                "period": "annual",
                "detect": {"credit": {"payee": "edit credit"}},
            }
        ]
    )
    accounts = [Account("a", "Card")]
    cr = Txn("cr", "a", date(2026, 12, 20), 25000, "Edit Credit", "")
    txns = [Txn("x", "a", date(2026, 7, 10), -500, "Coffee", ""), cr]
    key = ("edit", "a", date(2026, 1, 1))
    result = collect(catalog, accounts, txns, threshold=0.85, ai_decisions={}, user_decisions={})
    row = statuses(
        catalog,
        accounts,
        txns,
        result.evidence,
        {key: OverrideStatus.USED},
        date(2026, 1, 1),
        date(2026, 12, 21),
        {key: 1},
    )[0]
    by_id = {t.id: t for t in txns}
    assert captured_between(row, by_id, date(2026, 7, 1), date(2027, 7, 1)) == 25000
    assert captured_between(row, by_id, date(2026, 1, 1), date(2027, 1, 1)) == 50000
