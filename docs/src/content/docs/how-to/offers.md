---
title: Track Card Offers with Offers
description: Use the Offers app to see which credit card and subscription credits are used or unused in each period, review unclear transactions, get Telegram reminders, and edit the offer catalog.
keywords:
  - credit card credits tracker
  - amex gold credits tracker
  - sapphire reserve credits tracker
  - actual budget offers
  - unused card benefits
---

Offers (`apps/offers/`) reads the transactions in Actual Budget each day. It shows which card credits are used and which are unused in the current period. It also sends Telegram reminders before unused credits expire. Open the dashboard at `https://offers.sudhanva.me`.

## How Offers Works

```mermaid
flowchart LR
  Actual["Actual Budget"] -->|daily read| Sync["offers-sync CronJob"]
  Catalog["catalog.yaml"] --> Sync
  Sync -->|unclear transactions| AI["homelab-ai model chain"]
  Sync --> DB[("SQLite /data/offers.db")]
  DB --> Web["offers Deployment"]
  Sync --> Telegram["Telegram reminders"]
```

- Catalog: `apps/offers/catalog.yaml` lists the cards and their offers. Kustomize puts the file in the ConfigMap `offers-catalog`. A change to the file restarts the dashboard, and the next sync uses it.
- Sync: The `offers-sync` CronJob runs each day at 06:30 America/Los_Angeles. It runs the Actual Budget bank sync, then reads the on-budget accounts and all their transactions. The bank sync is the only change that Offers makes to Actual Budget. Keep `OFFERS_LOOKBACK_DAYS` empty: each sync replaces the stored transactions, so a shorter lookback removes the history of long periods.
- Dashboard: The `offers` Deployment serves a single-page app (React, TanStack Router and Query, shadcn/ui) and a JSON API under `/api` from the SQLite file. It writes only your corrections. The app source is in `apps/offers/web/`, and the container build compiles it.
- No manual work: The sync decides every offer state that transactions can show. You correct a state only when the transactions cannot show it, for example an in-app credit that paid an order in full, or an activation.
- Two kinds of offer: An in-app credit sits in an app account, for example Uber Cash or the DoorDash promos. An order on that platform that you pay with the card uses it. A statement credit posts back to the card, for example the dining credit or an Amex Offer. The posted credit shows that you used it.
- Card accounts: The `account` pattern of a card matches the names of Actual accounts. Each matched account gets its own copy of each offer.

## Daily Sync

```mermaid
sequenceDiagram
  participant Cron as offers-sync CronJob
  participant Actual as Actual Budget
  participant Bank as SimpleFIN Bridge
  participant DB as SQLite
  participant AI as homelab-ai
  participant TG as Telegram
  Cron->>Actual: Run the bank sync
  Actual->>Bank: Fetch new transactions
  Cron->>Actual: Read accounts and transactions
  Cron->>DB: Replace the snapshot
  Cron->>Cron: Apply the catalog rules
  Cron->>DB: Read cached AI answers and your answers
  loop Each new candidate, 40 at most
    Cron->>AI: Does this transaction count for this offer?
    AI-->>Cron: match, confidence, reason
    Cron->>DB: Cache the answer with the offer fingerprint
  end
  Cron->>DB: Write the evidence and the review list
  alt Newest transaction is more than 4 days old
    Cron->>TG: Send one stale-data warning each week
  else Data is current
    Cron->>TG: Send due reminders and the monthly summary
  end
  Cron->>DB: Record the sent message keys and the run
```

## Decision Order

Offers decides each transaction in this order:

- Step 1: A rule in the catalog decides a clear match. A rule match is final.
- Step 2: Your correction in the AI log decides a transaction that the rules cannot decide.
- Step 3: The AI decides the remaining transactions that contain a keyword of an offer. Offers applies every AI answer.
- Step 4: The AI log lists the answers with a confidence below `0.85`, so that you can check them. You do not have to.

```mermaid
flowchart TD
  T["Transaction on a matched account"] --> Active{"Offer active on this date?"}
  Active -- No --> Skip["Ignored"]
  Active -- Yes --> Rule{"Catalog rule matches?"}
  Rule -- Yes --> Evidence["Evidence (rule)"]
  Rule -- No --> Other{"Another offer's rule matched it,<br/>or it is a payment or transfer?"}
  Other -- Yes --> Skip
  Other -- No --> Keyword{"Keyword match, or a credit<br/>equal to the offer value?"}
  Keyword -- No --> Skip
  Keyword -- Yes --> Answer{"Your correction in the AI log?"}
  Answer -- "Counts" --> Manual["Evidence (manual)"]
  Answer -- "Does not count" --> Skip
  Answer -- "No correction" --> Cached{"Cached AI answer for<br/>this offer version?"}
  Cached -- No --> Ask["Ask the AI in this sync"]
  Cached -- Match --> AIEvidence["Evidence (AI)"]
  Cached -- "No match" --> Skip
  AIEvidence -. "Confidence below 0.85" .-> Log["Also listed in the AI log"]
```

After the decisions, Offers applies these steps:

- A credit counts for one offer only, the first offer in catalog order whose rule matches it.
- A credit moves to the period of the purchase that it pays back: the latest earlier purchase for the same offer, within 45 days. A credit that posts in the next month counts for the month of the purchase.
- A credit that posts up to 60 days after the end date of an offer still counts.
- In an offer with `promos`, each purchase in date order takes the first free promo whose `payee` matches it. A promo without `payee` takes a purchase only when no specific promo matches.

The AI never overrules a rule. It sees a transaction only when no rule matched it. Offers keeps each AI answer in SQLite with the offer fingerprint. The AI sees each transaction once for each version of an offer. When you change the name, `how_to_use`, `promos`, `keywords`, or `ai_hint` of an offer, the AI decides its transactions again. A change to a value, a date, or a rule keeps the cached answers. Each sync asks the AI a maximum of 40 times (`OFFERS_AI_MAX_CALLS`). If the AI is not available, the transactions wait for the next sync.

The AI prompt contains the card name, the offer, and the date, amount, payee, and bank description of the transaction. It does not contain the account name.

## Calendar Cycles and Card-Member Years

Each offer resets on a fixed cycle. The cycle does not depend on the date that you pay the annual fee, except for a card-member year.

| `period` | Resets |
| --- | --- |
| `monthly` | On the 1st of each month |
| `quarterly` | On January 1, April 1, July 1, and October 1 |
| `semiannual` | On January 1 and July 1 |
| `annual` | On January 1 |
| `cardmember_year` | On the account anniversary, which is the month in which the annual fee posts |
| `once` | It does not reset. It runs from `valid_from` to `valid_to` |

Offers finds the annual fee with the `fee_payee` rule of the card. The month of the latest fee starts the card-member year and the fee year of the card. When Actual Budget has no fee transaction, `anniversary_month` in the catalog sets the month, and the dashboard marks it as estimated.

The fee year is the 12 months between two annual fees. The card header compares the credits captured in the fee year with the fee. A posted credit counts on its posting date, including when the period also has a partial mark. A use without a credit counts in the period in which it starts.

If a card has `extra_fees`, the card header compares the credits with the annual fee plus the extra fees, and it lists each fee. The catalog has two extra fees:

- Chase Sapphire Reserve: one authorized user card, $195 a year, as the Chase pricing and terms list it. The authorized user card has a different name on it, but it is on the same account and statement, so its purchases are in the same Actual account. The authorized user gets their own Priority Pass, Chase Sapphire Lounge, and Air Canada lounge access. The two cards share the statement credits of the account (Chase terms, checked 2026-12-19): the travel credit, The Edit, the 2026 Chase Travel hotel credit, the dining credit, StubHub, Peloton, and the Global Entry credit give one credit for the account, not one for each card. Lyft gives one $10 credit for the account each month, to the person who added the card to the Lyft app first. Apple TV, Apple Music, and IHG Platinum status are for the primary cardmember only. DoorDash limits its promos for each person, and the authorized user can activate DashPass in their own DoorDash account. Chase does not say that this gives a second set of monthly promos, so the catalog counts one set.
- Robinhood Gold Card: the card has no annual fee, but it needs a Robinhood Gold membership, $50 a year. The membership posts on the card as `Gold Annual Subscription`, so `fee_payee` matches it and sets the fee year. The 3% rewards pay for the membership, but Offers does not count rewards, so this card shows $0 of the fee earned back.

## Rewards and Totals

Each card in the catalog can have a `rewards` block with its earning rates. The tracker shows the rates under the card name, for example `4x restaurants` or `3% everything else`. Offers does not estimate reward dollars: bank data does not show the points or cash back that an issuer pays, so the tracker shows only the rates.

The card header shows the real total: the credits captured since the first transaction of the account in Actual Budget, and the number of months. A captured credit is a statement credit that posted, an in-app credit that a purchase used, or a period that you marked as used. The summary at the top adds the totals of all cards.

The tracker shows every card in the catalog, even a card with no offers. Accounts in Actual Budget that no card matches show below the tracker, except the accounts that match `ignore_accounts`.

| Field | Meaning |
| --- | --- |
| `rewards.currency` | `cash` (percent back) or `points` (points for each dollar) |
| `rewards.program` | The points program, for example Membership Rewards |
| `rewards.base` | The rate for all other purchases |
| `rewards.bonuses[].name`, `rate`, `types` | A bonus rate and the merchant types that it covers |
| `rewards.bonuses[].cap` | `amount` in dollars, `period` (`quarter`, `year`, or `cardmember_year`), and `after_rate` |
| `rewards.bonuses[].valid_from`, `valid_to`, `activation_offer`, `note` | The dates of the bonus, the activation offer that it needs, and a short note |
| `ignore_accounts` | A regular expression for the accounts that are not cards |

## Offer States

| State | Meaning |
| --- | --- |
| Credited | The issuer posted the full credit |
| Partly credited | The issuer posted part of the credit, or you used some of the promos of a multi-use offer |
| Used, credit pending | A qualifying purchase exists, and the credit is not posted yet |
| Used | A qualifying purchase exists for an offer that the issuer applies in an app, for example Uber Cash or a Lyft credit. Or you marked the offer as used |
| Unused | No evidence in this period |
| Skipped | You skipped the offer for this period |
| Activate | An activation offer, for example quarterly 5% categories. Transactions cannot show an activation, so the dashboard shows it as a reminder, not as an open offer |

Offers computes the state of each offer in each period from the evidence and your mark:

```mermaid
flowchart TD
  Start["Offer in one period"] --> Kind{"Activation offer?"}
  Kind -- Yes --> Marked{"Marked activated?"}
  Marked -- Yes --> Activated["Activated"]
  Marked -- No --> Activate["Activate"]
  Kind -- No --> Mark{"Your mark?"}
  Mark -- "Not interested" --> Skipped["Skipped"]
  Mark -- "I used it" --> UsedMark["Used, full value"]
  Mark -- None --> Credit{"Issuer credits in the period?"}
  Credit -- "Full value" --> Credited["Credited"]
  Credit -- "Part of the value" --> Partial["Partly credited"]
  Credit -- None --> Purchase{"Qualifying purchases?"}
  Purchase -- None --> Unused["Unused"]
  Purchase -- "Yes, and the offer has a credit rule" --> Pending["Used, credit pending"]
  Purchase -- "Yes, as many as uses" --> Used["Used"]
  Purchase -- "Yes, fewer than uses" --> PartUse["Partly credited"]
```

A period ends at the end date of its offer. A period that starts more than 7 days before the first transaction of its account shows "Before your data" instead of "Missed". A period whose data starts in its first 7 days shows "Missed" when it ended unused, so check the first month of an account by hand.

A credit that posts after the end date of an offer, within the 60-day grace, counts for the last period of the offer. A purchase that waits for its credit does not count as missed in the summary or in the monthly Telegram message.

The history of each offer starts at the first transaction of its account in Actual Budget. A period before that date does not count as missed. The card totals on the dashboard count the current calendar year. The offer pages show the full history.

## Step 1: Read the Tracker

Open `https://offers.sudhanva.me`. The tracker shows each card with its offers as rows and the last six months as columns. The current month has a shaded column.

| Mark | Meaning |
| --- | --- |
| Green check | Used or credited |
| Half circle | Partly used. The caption shows the uses or the amount |
| Dashed ring | Open in the current period. The caption shows the amount left, or the days left in the last 7 days |
| Red cross | Missed. The period ended unused |
| Question mark | The period starts before your data, so earlier use is not visible |
| Clock | A purchase waits for its credit |
| Dash | You marked it not interested |

- Each offer row shows its next reset date. A row that follows the card-member year says **Card year**.
- The card header shows the fee year, the credits captured in it, and the date that the annual fee posted.
- **When do credits reset?** above the legend explains the cycles for your cards.
- An offer with a longer period, for example a half-year credit, shows one wide cell across its months.
- An amber dot on a cell means that matching orders were paid with another card. Pay with this card to use the credit.
- The summary at the top covers every period that is open today, also the half-year, yearly, and card-year periods that started before this month. It shows the amount used in those periods, the amount still open, and the amount missed in the periods that ended last month.
- A banner shows when Actual Budget has no transactions in the last 4 days.
- Select a cell to open a small panel in place. It shows the state, the cycle of the offer, the notes, and the correction buttons. Its **History and transactions** link opens the offer page.
- Select an offer name to see each period with the transactions that count for it.
- The **Cards** page shows the fee year of each card, the cycle of each offer, and the credits that no offer explains.

## Step 2: Correct a State

You do not have to do anything. Correct a period only when the transactions cannot show it:

- Select the cell of the period in the tracker. Select **I used it** for a use that the transactions cannot show, for example a hotel credit that has not posted yet, or an in-app credit that paid an order in full. Select **I activated it** for an activation.
- Select **Not interested** to stop an open period from counting.
- An offer with several equal uses, for example the two $250 credits of The Edit, also has **I used 1 of 2**. The period then counts the share that you used, and the rest stays open with its reminder. A credit that posts later counts as another use.
- Select the cell again and select **Undo my mark** to remove a correction. The **Undo** button on the confirmation message does the same.
- The cell changes at once. A small hand icon marks the cells that you corrected. The offer page has the same buttons for each period.
- The **AI log** lists the AI answers with a low confidence. Select **Wrong? Flip it** to reverse one. Offers keeps each correction in the `user_decisions` table as a test case.

## Step 3: Get Telegram Reminders

The sync sends these messages to the Telegram chat in `TELEGRAM_CHAT_ID`. The bot token comes from `kv/telegram/bot` (property `token`).

| Message | When |
| --- | --- |
| Offers that end soon | An offer is unused or partly credited, and its period ends soon: in 5 days or less for a monthly offer (`OFFERS_REMINDER_DAYS`), 14 days for a quarterly offer, and 30 days for a half-year, yearly, card-year, or one-time offer. For an activation offer, in the first 5 days of its period |
| Monthly summary | When the data covers the previous month, for the periods that ended in that month. One message for each month |
| Stale data | Once each week while the newest transaction is more than 4 days old. Reminders about unused credits and the monthly summary wait until the data is current. Activation reminders do not wait |
| Bank sync failed | Once each day while the bank sync fails for an account. It names the accounts |

The `notifications` table keeps a key for each message, so a message goes out one time only.

## Step 4: Change the Catalog

Add an offer when a card gets a new benefit, when you add an Amex Offer or a Chase Offer to a card, or when **Credits not linked to an offer** shows a credit that repeats. A merchant offer, for example `amex-offer-paramount-plus`, is an offer with `valid_from` and `valid_to` set to the dates of the offer. Change an offer when its value, period, merchants, or end date changes. To retire an offer, set `valid_to`. Do not delete it, because the history of past periods uses it.

```mermaid
flowchart LR
  Find["New benefit, or a repeating<br/>unlinked credit"] --> Edit["Edit apps/offers/catalog.yaml"]
  Edit --> Check["uv run offers check-catalog<br/>uv run pytest"]
  Check --> Push["Push to master"]
  Push --> CI["CI: pre-commit and tests"]
  Push --> Argo["ArgoCD: new offers-catalog<br/>ConfigMap name"]
  Argo --> Restart["Dashboard restarts<br/>with the new catalog"]
  Argo --> NextSync["Next sync: 06:30, or a Job<br/>from the CronJob"]
  NextSync --> Fingerprint["Changed offers get a new fingerprint,<br/>so the AI decides them again"]
  Fingerprint --> Dashboard["Dashboard shows the new<br/>offer for every period"]
```

Each card has these fields:

| Field | Meaning |
| --- | --- |
| `id` | Lowercase identifier |
| `name`, `issuer` | Display names |
| `annual_fee` | The fee in dollars. The dashboard compares the captured credits with it |
| `account` | A case-insensitive regular expression for the Actual account names of this card. Use the product name only. Do not put account numbers in the catalog |
| `fee_payee` | Optional. A regular expression for the annual fee transaction. The month of the latest fee sets the card-member year |
| `anniversary_month` | Optional. The first month of the card-member year, used when Actual Budget has no annual fee transaction |
| `extra_fees` | Optional. A list of other yearly costs of the card, each with a `name` and an `amount`, for example an authorized user card or a membership that the card needs. The fee year compares the credits with the annual fee plus these fees |

Each offer has these fields:

| Field | Meaning |
| --- | --- |
| `id`, `card`, `name` | The offer identifier, the card `id`, and the display name |
| `value` | The value in dollars for each period |
| `period` | `monthly`, `quarterly`, `semiannual`, `annual`, `cardmember_year`, or `once`. A `once` offer has one period from `valid_from` to `valid_to`, for example an activation that you do one time |
| `kind` | `credit` (default) or `activation` |
| `valid_from`, `valid_to` | Optional dates. Past periods keep the offer as it was |
| `enrollment` | `true` if the offer needs enrollment or activation |
| `uses` | The number of uses in a period, for an offer of equal uses. One qualifying purchase of a two-use offer shows it as partly used |
| `promos` | Optional. A list of promos with a `name`, a `value`, and an optional `payee` regular expression. Offers sets `value` to their sum and `uses` to their number. Use it when the promos have different values or different merchants, for example the DoorDash promos |
| `how_to_use` | A short instruction for the dashboard and the AI |
| `detect.credit` | A rule for the credit that the issuer posts on the card |
| `detect.usage` | A rule for a qualifying purchase. Set `scope: any` if a purchase on any account counts |
| `detect.keywords` | Whole words that send a transaction to the AI when no rule matches |
| `detect.ai_hint` | The eligibility text that the AI uses |

A rule has a `payee` regular expression, which Offers tests against the payee name and against the bank description (including Actual Budget's notes field, where SimpleFIN stores the raw bank memo). It can also have `min_amount` and `max_amount`.

Validate the catalog before you push:

```bash
cd apps/offers
uv run offers check-catalog
uv run pytest
```

## Step 5: Run a Sync Now

Start a Job from the CronJob:

```bash
kubectl -n offers create job --from=cronjob/offers-sync offers-sync-manual
kubectl -n offers logs -f job/offers-sync-manual
```

## Bank Sync

The sync runs the Actual Budget bank sync before it reads the transactions (`OFFERS_BANK_SYNC: "true"` in `apps/offers/cronjob.yaml`). The bank sync imports new transactions from SimpleFIN Bridge, in the same way as the **Sync** button in Actual Budget. To stop the bank sync, set `OFFERS_BANK_SYNC` to `"false"`.

The sync imports each linked account separately and saves it to Actual Budget at once. An account that fails, for example one that SimpleFIN marks as "needs your attention", does not stop the other accounts. When an account fails:

- The run message in the `runs` table ends with `bank sync failed for` and the account names.
- Telegram gets one message each day that names the accounts. Fix the connection at SimpleFIN Bridge, then run the bank sync in Actual Budget.

Before December 2026 the sync imported all accounts in one step. One failing account then stopped Actual Budget from saving any account, while Offers still showed the imported transactions. Actual Budget had no transactions after November 23, 2026, and the stale-data warning did not fire.
