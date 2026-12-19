# AI usage

**Tool:** Claude (Anthropic), in a single long session. Nothing else.

**What I had it do**
- Read both CSVs in full and profile them (town spellings, duplicate re-keyed codes, status vs billing, missing GPS, closest outlet pairs).
- Draft `server.py`, the two HTML pages, the README, and a simulated-visit seeder.
- Write throwaway scripts to exercise the API, including the shared-wall check-in.

**What I decided myself** (edit this to be true for you): one town per BDM, the five-step structure, PIN-over-GPS for shared walls, and ranking by billing instead of the status column.

**One specific place the AI was wrong, and how it was caught**
My first shared-wall test assumed it would find two outlets in one town less than 60 m apart that both had a phone number. It found none, so the script crashed.
The cause was the assumption, not the code: in this data the closest distinct shops are 45 m or more apart, and the only outlets at *identical* coordinates are the re-keyed duplicates (OA0798 onwards).
So "three shops share a wall" does not show up in this data as three near GPS points. It shows up as duplicate records. That changed the design: duplicates are merged first, and the 120 m PIN check stays as the defence for real neighbours.
It was caught only because the test crashed, which is why I rewrote it to sort all pairs by distance instead of trusting the premise.

**Not checked / limits**
- The priority weights and tier cut-offs are judgment calls and were not validated against outcomes.
- The UI was exercised through its API and served pages, not on a physical phone.
- Fields like the priority weights were set before the visit log was seen, then checked against it (the log confirms visits are spread evenly across tiers). Nothing is tuned to outcomes.
