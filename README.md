# Beat: a visit tool for BDMs first, managers second

```
python3 server.py --demo      # then open http://localhost:8000   (manager view: /manager.html)
```
Python 3.9+ standard library only. No install, no build, no accounts. Drop `--demo` for an empty visit log.
`--demo` seeds three weeks of simulated visits (two BDMs deliberately behave badly) so the manager view has something to show.
A real run starts empty.

## What it does
**BDM (phone, `/`)**
- Opens on *Today*: about 7 stops, ordered as a walking route, each with one line on why it matters ("Did not bill in Jul, was ₹3.2L/month").
  The week is 42 outlets ranked by billing at stake, split into six geographic days.
- At the shop: last month vs this month and a six-month bar chart, then **exactly five steps**, which differ by outlet type.
  1. Walk through the numbers.
  2. What is holding them back (tap one).
  3. What we will do (tap one).
  4. Amount collected.
  5. Next order.
- Each step is a tap or one number, so the checklist and the log are the same screen. Nothing to fill in afterwards.
- Any outlet in the BDM's territory can be found and visited off-plan. That is recorded, not blocked.

**Manager (`/manager.html`)**
- Per BDM: coverage of top-tier (A) outlets, share of *time* spent on A outlets, average minutes, checklist completion, and the share of visits that can be trusted.
- Also per BDM: collections, units ordered, and billing at risk at slipping or lapsed outlets nobody has visited.
- A table of visits not to take at face value, with the reason.
- Blocker counts, which are the nearest thing to the voice of the customer.

## How "which shop were you standing in" is answered
1. GPS at check-in, compared to the shop's location. The server computes every flag. The client is not trusted.
2. If any other outlet is within 120 m of the phone, or there is no GPS, the BDM must ask the owner for **the last 4 digits of their mobile**. This is the shared-wall answer. GPS cannot separate three shops on one wall, but the owner's phone can.
   A wrong or skipped PIN still lets the visit proceed (the tool must not block a BDM), but it is marked *unverified* and shows in the manager's list.
3. A first verified visit to a shop with no GPS on file (about 105 of them) captures its location.
4. Other flags: more than 200 m from the shop, weak GPS, under 3 minutes, fewer than 3 of 5 steps done, impossible travel between consecutive check-ins.

## What I found in the data (and did about it)
- **23 outlet codes are the same shop re-keyed** (the OA0798+ block: same owner, onboarding date and town, sometimes the same GPS to six decimals).
  They carry billing, so I merged them into the original code. Without this, a shop looks like two accounts, one of them "new".
- **Status is unreliable.** It is blank for 77 shops. Some "Inactive" shops are among the biggest billers (OA0011 billed ₹53L in July).
  Activity is derived from billing (Billing / Slipping / Lapsed / Never), and the status column is ignored.
- 19 spellings of 12 towns, four date formats, phone formats (`+91`, hyphens, `0` for none), credit days as `30`, `30 days`, `COD` or blank, nine blank outlet names, and uppercase or trailing-space names.
  All normalised. Anything unparseable becomes "unknown", never a guess.
- **Billing falls from 457 shops in Feb to 279 in Jul.** The "gone quiet" problem is real and recent, so slipping outlets with real history rank highest.

## What the old visit log shows (5,904 visits, May to Jul 2026)
- **Time is not following money.** Top-tier (A) outlets bring 82% of billing but got 19% of visits. Visits per outlet are 7.2 (A), 7.1 (B), 7.7 (C), so every outlet gets about the same attention.
- **40% of visits went to outlets that never billed** in the six months (310 outlets).
- **15% of visits** are "shop closed" or "owner not available", and 14% have no duration.
- 212 Sunday visits. 26 BDM-days with more than 12 visits (one has 26). 219 same-BDM, same-outlet, same-day repeats. 31 check-ins between 11 pm and 4 am. 170 visits logged against the duplicate outlet codes.
- Purpose is free text with spellings like `routine` and `Routine visit`, and 534 are blank, so I did not use it. The new tool replaces it with the fixed blocker and help choices.
- I did not try to prove the log is fiction. It has no GPS, so it cannot be checked for presence. These are patterns that need a conversation, not a verdict on any BDM.

## Assumptions
- All four files are used. `bdms.csv` gives one town per BDM (12 towns for 12 BDMs), so a BDM's territory is a whole town.
  The old visit log is used in two ways: the manager view audits it as a baseline, and the planner counts its visits (excluding "shop closed" and "owner not available") when deciding which outlets are overdue.
- "This month" is the latest month in the billing file (Jul 2026). In production it rolls forward.
- Priority = average monthly billing when active × a multiplier (Slipping 1.6, down 30%+ 1.4, Lapsed with history 1.2, steady 1.0, tiny 0.4) + a bonus for time since last visit.
  Tiers: A is the top 20% by average billing, B the next 30%, C the rest. These are judgment calls, easy to change in `enrich()`.
- Selecting a BDM is a dropdown, not a login.

## Left out, on purpose
- **Receivables.** There is no ledger in the data, so the tool cannot say *what* is owed. It records what was collected and shows credit days. This is the biggest gap in step 4 of the checklist.
- Auth, offline mode, photos, push notifications, a map view, editing the beat, and multi-month history beyond the six months supplied.
- Browsers only give location on https or localhost. On a laptop the demo uses **Simulate GPS at this shop**, which is marked `simulated_gps`. On a real phone you need https (any tunnel or host will do).

## What I would do next
1. Get the real visit log and compare it to the GPS-verified data for a month. That measures how much of the old log was fiction.
2. Add receivables per outlet so step 4 says "₹1.2L overdue, 40 days".
3. Offline-first (a service worker plus a sync queue). Tamil Nadu coverage is patchy, so this is the first thing a BDM would complain about.
4. Let the BDM pick their own five from the plan on Monday, and learn from what they drop.
5. Replace the PIN with a one-time tap on the owner's phone (WhatsApp or SMS link). It is harder to fake and no one has to dictate digits.
6. Test the priority weights against next month's billing: did visited slippers recover more than unvisited ones?

## Files
`server.py` (cleaning, planning, API, trust flags, demo seed) · `static/index.html` (BDM app) · `static/manager.html` · `data/` (the CSVs) · `visits.db` (created on first run).
