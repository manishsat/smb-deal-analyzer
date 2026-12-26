---
name: smb-deal-analyzer
description: >-
  Investigates who acquired a small business (SMB), whether the buyer is an
  individual, search fund, or private equity firm, how the acquisition was
  financed (SBA 7(a) loans, lender UCC-1 liens, equipment leases), the full
  prior-owner chain, and the implied purchase price, debt service, and DSCR.
  Use when a user asks to research a sold small business, identify the buyer
  or lender behind an LLC or corporation, check state SOS/UCC filings, pull
  SBA 7(a) FOIA loan history, back-solve an acquisition price from an SBA
  loan, or generate a single-deal Business Sale & Buyer Report.
---

# SMB Deal Analyzer

Reconstructs a small-business acquisition's **current buyer, acquisition
lender, SBA 7(a) loan terms, implied purchase price, DSCR, and ownership
chain**—strictly separating **verified government records** from
**calculated estimates**.

## Output Folder Rule (MANDATORY)

Always save **every** file for a deal—both intermediate JSONs and the final
`.pdf`, `.docx`, `.html`, and `.md` reports—inside a single per-business
subfolder: **`smb-deal-analyzer-runs/<business-slug>/`** (outside this plugin
repo). **Never** write report files directly into the workspace root.

## Priority Model (P0 Fast First)

- **P0 — Current / Latest Transaction (always run first, fast):**
  1. Scan **only `FY2020–Present`** SBA 7(a) FOIA CSV (cached locally so repeat
     queries finish in seconds).
  2. Check **state SOS** + **UCC lien filings** (one portal at a time!) to
     confirm entity officers, mailing address, equipment leases, and lenders.
  3. Compute **implied purchase price (75%–90% LTV), `PMT` debt service, DSCR,
     and Rate × SDE sensitivity** + **PE vs. Individual verdict**.
- **P1 — Prior-Owner Chain (lightweight, last 2 transfers, names only):**
  - By default, trace only the **last 2 prior buyer/seller transfers (names &
    entity names only — no historical financials or pre-2020 loan deep dives)**
    via state SOS/DOR, `FY2020–Present` SBA records, and local press/BBB.
  - Run `--all-decades` (`FY1991–FY2019` SBA CSVs) **only** if the user
    explicitly asks to go further back than the last 2 transfers.

## Dependencies

- **Optional existing skills / tools** (reuse when available):
  - `gmail`: check prior broker/seller emails for asking price, revenue, SDE,
    or lease hints (only when the user mentions email history).
  - Local deal folders / `Downloads`: check for previously saved CIMs, tax
    returns, or broker profiles if the user asks to include existing docs.
  - `gdrive`: upload a generated `.xlsx` as a native Google Sheet only if asked.
  - **Built-in `browser` subagent**: interactive state SOS/DOR/UCC portals.
- **Python 3.10+ stdlib only** for `scripts/deal_analyzer.py` (`urllib`,
  `csv`, `json`, `argparse`, `re`, `time`). Zero `pip` installs needed.

## Human-in-the-Loop CAPTCHA Rule (MANDATORY)

State portals frequently gate access with **Cloudflare Turnstile, Google
reCAPTCHA, or Imperva/hCaptcha**. **Never batch 4–5 portals in one browser run
and never wait silently on a bot check:**

1. Open **one portal at a time**.
2. The **instant** a CAPTCHA/Turnstile/hCaptcha appears, **stop immediately**
   and send a clear message to the user containing:
   - Exact URL open in the browser pane
   - What check to complete (e.g., *"Click 'I am human'"*)
   - Exact search term to run (if post-check APIs block automation, e.g., CA SOS
     Imperva HTTP 429)
3. **Never** solve, click through, or bypass any bot check.
4. Resume **only** after the user confirms they completed the check.

## Quick Start (Generic Example)

```bash
# 1. P0 — Fast SBA 7(a) lookup (FY2020–Present, cached locally for reuse)
#    Note: requires outbound network access to data.sba.gov on first download.
python3 scripts/deal_analyzer.py sba-lookup \
  --query "123 MAIN ST" \
  --query "HARBOR MAIL" \
  --state WA \
  --naics 561431 \
  --limit 25 \
  --output out/sba_hits.json

# 2. Optional P0b — Cross-check discovered legal entities across ALL states (uses cache!)
python3 scripts/deal_analyzer.py sba-lookup \
  --query "HARBOR HOLDINGS INC" \
  --query "PRIOR BUYER LLC" \
  --limit 25 \
  --output out/sba_entities_all_states.json

# 3. Optional P1 — Only if user wants deep pre-2020 history (downloads older CSVs once)
python3 scripts/deal_analyzer.py sba-lookup \
  --query "123 MAIN ST" \
  --state WA \
  --all-decades \
  --limit 25 \
  --output out/sba_all_decades.json

# 4. Back-solve implied purchase price, PMT debt service, DSCR & sensitivity
python3 scripts/deal_analyzer.py model-deal \
  --loan 900000 \
  --rate 0.085 \
  --term-months 120 \
  --sde 250000 \
  --revenue 800000 \
  --fees-wc 50000 \
  --seller-note 0 \
  --output out/model.json

# 5. Render Business Sale & Buyer Report as PDF + Word (.docx) + HTML + MD
#    Save EVERYTHING inside smb-deal-analyzer-runs/<business-slug>/!
python3 scripts/deal_analyzer.py render-report \
  --deal-name "Harbor Mail & Print (Anytown, WA)" \
  --address "123 Main St, Anytown, WA 98001" \
  --buyer "Jane Doe / HARBOR HOLDINGS INC. (UBI 605 000 000)" \
  --buyer-type "Individual buyer (not private equity)" \
  --sba-json smb-deal-analyzer-runs/harbor-mail/sba_hits.json \
  --model-json smb-deal-analyzer-runs/harbor-mail/model.json \
  --filter-naics 561431 \
  --timeline-json smb-deal-analyzer-runs/harbor-mail/timeline.json \
  --conclusion "Individual buyer (not private equity) acquired the store via Harbor Holdings Inc." \
  --conclusion "Financed with a $900K SBA 7(a) loan; estimated price is ~$950K–$1.15M depending on down payment." \
  --notes-item "Records before 2016 were not reviewed in this report." \
  --format all \
  --output smb-deal-analyzer-runs/harbor-mail/Harbor_Mail_Report
```

## Workflow

1. **Collect anchors:** Brand/DBA name, exact street address, state, known
   seller/broker (never assume a broker is a prior owner!), and any reported
   revenue, SDE, or asking price. Check `gmail` or local folders only if asked.
2. **Run P0 `sba-lookup` (fast, street-address-first):**
   - Pass `--query` with the **street address** (e.g., `"123 MAIN ST"`) and
     **brand keywords**—never search only the DBA name!
   - **Never filter strictly by city** (borrowers occasionally list a nearby
     home city on the SBA form). Use `--state` on Pass 1, then run a **2nd
     no-`--state` pass** on any discovered entity names (using the cached CSV)
     to catch sibling acquisitions or out-of-state holdings.
   - Note: `data.sba.gov` has no search API—only static decade CSVs—so the
     script caches downloaded files in `~/.cache/smb-deal-analyzer/`
     (configurable via `--cache-dir`, disable with `--no-cache`).
3. **Check State Registries & UCC (one portal at a time!):**
   - Follow [references/state_registries.md](./references/state_registries.md).
   - Extract entity type, jurisdiction (local corp vs. Delaware), formation
     date, mailing address (**single-family home vs. commercial PE office?**),
     and sole vs. institutional governors.
   - Inspect **every UCC row**, including **`Paper Record`** entries without
     PDFs! Separate **equipment leases** (copiers/POS) from **acquisition bank
     liens**.
   - Stop immediately on any CAPTCHA/Turnstile/hCaptcha and hand off to user.
   - **Cap follow-up SOS loops:** once the active buyer, governors, and last 2
     prior entities are verified, move promptly to UCC + report generation
     instead of chasing every governor's unrelated side LLCs.
4. **Build P1 Ownership History (who bought & sold previously):**
   - Combine active + inactive entities at the street address from state SOS/DOR,
     prior `Change of Ownership` SBA borrowers, **local news / BBB profiles**,
     and **DOL Form 5500** 401(k) listings.
   - Skip financials for earlier owners unless specifically requested; save as
     a simple JSON array for `--timeline-json`:
     `[{"period": "...", "owner": "...", "entity": "...", "ubi": "...", "source": "...", "notes": "..."}]`.
5. **Buyer-vs-PE Classification:**
   - Local profit corp + sole individual governor + residential mailing address
     + **0 SEC EDGAR Form D filings** + **SBA 7(a) loan** (bars passive PE funds
     and requires personal guarantees on 20%+ owners) → **Individual /
     small-business buyer**, not institutional PE.
   - Multi-state Delaware LLC/LP + institutional board + Form D + non-SBA
     credit facility → **likely PE / search fund**.
6. **Model & Render Report (Human-Ready Output):**
   - Run `model-deal` and `render-report` saving **all outputs inside `smb-deal-analyzer-runs/<business-slug>/`**.
   - Write like a **human analyst memo** — **never** include internal CLI flags
     (`--all-decades`), priority tiers (`P0`/`P1`), developer jargon, or local
     filesystem paths inside the report text. For example, write *"Records
     before 2016 were not reviewed in this report."*
   - Pass `--sde-assumed` whenever seller profit (SDE) was not disclosed and an
     illustrative baseline is used.
   - Pass **3–4 crisp `--conclusion` bullets** (not one giant paragraph) and
     use **`--notes-item`** bullets for disambiguation (e.g., unrelated
     same-name stores) and unchecked/blocked records—never stuff unrelated
     companies inside a store's own Ownership History row.
   - Always distinguish verified government **facts** from calculated or
     estimated figures.
   - **Single-deal focus — NO unsolicited comps / "Market Context":** Do **not**
     include unrelated nearby businesses, regional loan comparisons, or a
     "Market Context" table unless the user explicitly asks for comparable
     sales. On **zero-SBA deals**, simply state **"No SBA 7(a) loan found"**,
     omit purchase-price back-solve/loan-sensitivity tables, and summarize
     likely non-SBA financing (cash, conventional loan, seller financing, or
     HELOC).

## Utility Script Subcommands (`scripts/deal_analyzer.py`)

| Subcommand | Purpose | Key Flags |
| :--- | :--- | :--- |
| `sba-lookup` | Downloads (once, cached) & searches `data.sba.gov` 7(a)/504 FOIA CSVs | `--query` (repeatable), `--limit` (required), `--output`, `--all-decades`, `--cache-dir`, `--no-cache`, `--csv-path` |
| `model-deal` | Computes LTV price back-solve, `PMT` debt service, DSCR, total interest & rate × SDE matrices | `--loan`, `--rate`, `--term-months`, `--sde`, `--revenue`, `--fees-wc`, `--seller-note`, `--output` |
| `render-report` | Generates a Business Sale & Buyer Report (`.pdf`, `.docx`, `.html`, `.md`) with page numbers, Goal box, SBA status glossary (incl. `COMMIT`), Cash Flow vs. DSCR explanations, Conclusion bullets, and Notes & Limitations | `--deal-name`, `--sba-json`, `--model-json`, `--sde-assumed`, `--conclusion` (repeatable), `--notes-item` (repeatable), `--format all\|pdf\|docx\|html\|md`, `--filter-naics`, `--timeline-json`, `--output` |

## Rate Limiting & Network Access

- **`data.sba.gov`:** 1 req/sec minimum pacing (`time.monotonic()`), retries
  5xx/network errors with exponential backoff (up to 3 attempts), raises
  `RateLimitError` on HTTP 429. Note: sandboxed terminals return HTTP 403
  against `data.sba.gov` and require outbound network access on the first
  download (subsequent runs read from `--cache-dir` completely offline!).

## Common Mistakes

1. **Running `--all-decades` by default:** Downloads 3 extra large CSVs (~400+ MB). Stick to cached `FY2020–Present` (P0) unless deep pre-2020 history is needed.
2. **Batching multiple CAPTCHA-gated portals silently:** Always run one portal at a time and alert the user immediately when blocked.
3. **Ignoring `"Paper Record"` UCC rows:** Bank acquisition blanket liens often appear as `Paper Record` rows with no downloadable PDF.
4. **Filtering SBA FOIA strictly by city:** Borrowers sometimes list a home city or neighboring town instead of the storefront's city.
5. **Assuming SBA loan = exact purchase price:** Back-solve across 75%–90% LTV, subtract fees/WC ($35K–$75K), add any standby seller note, and always label it an **`ESTIMATE`**.
6. **Assuming `"Holdings Inc."` + out-of-state address = PE firm:** Check state of formation, sole vs. institutional governors, residential vs. office address, SEC Form D, and SBA 7(a) eligibility.
7. **Forgetting PMB / tenant false positives:** Private mail centers host dozens of unrelated tenant LLCs at the same street address—pass `--filter-naics` to `render-report` so unrelated businesses are excluded cleanly.
