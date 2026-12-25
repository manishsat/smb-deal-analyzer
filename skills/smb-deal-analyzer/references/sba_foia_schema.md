# SBA 7(a) & 504 FOIA Dataset Reference

## Why Full CSV Scans Are Used (No Search API)
`data.sba.gov` does **not** expose a server-side search API for individual
borrowers—it only publishes **static bulk CSV files split by decade**:

- **Landing page:** `https://data.sba.gov/dataset/7a-504-foia`
- **7(a) decade CSVs:**
  - `FOIA_7a_FY2020_Present_asof_YYMMDD.csv` *(~185–210 MB — **default P0 scan**)*
  - `FOIA_7a_FY2010_FY2019_asof_YYMMDD.csv` *(optional `--all-decades`)*
  - `FOIA_7a_FY2000_FY2009_asof_YYMMDD.csv` *(optional `--all-decades`)*
  - `FOIA_7a_FY1991_FY1999_asof_YYMMDD.csv` *(optional `--all-decades`)*
- **504 CSVs:** `FOIA_504_FY2010_Present_asof_YYMMDD.csv`, `FOIA_504_FY1991_FY2009_asof_YYMMDD.csv`
- **Refresh cadence:** Updated quarterly (~1 month after each federal quarter
  ends). Check `AsOfDate` in the returned rows.

## Speed & Caching Strategy
Because the files are static per quarter, **`deal_analyzer.py sba-lookup` caches
downloaded CSVs automatically** under `~/.cache/smb-deal-analyzer/` (override
with `--cache-dir`, bypass with `--no-cache`).
- First run downloads `FY2020_Present` once (~190 MB).
- Every subsequent search reads from disk in **~1–3 seconds** — even **offline
  inside a sandbox**!
- Only pass `--all-decades` when you explicitly want deep pre-2020 loan history
  (to avoid downloading 3 extra large CSVs unnecessarily).

## Search Pitfalls
- **Never filter strictly by city:** Older records sometimes list the owner's
  home city or a neighboring town instead of the storefront's city. Search by
  **street address** + **`--state`**, then run a **2nd no-`--state` pass** on
  discovered entity names to catch sibling acquisitions.
- **PMB / Mail Center false positives:** Private mail centers share one street
  address with dozens of unrelated tenant LLCs. Filter visually or pass
  `--filter-naics` (e.g., `561431`) to `render-report` to keep the main table
  focused on the target business.

## High-Value Columns
| Column | Meaning | Analysis Use |
| :--- | :--- | :--- |
| `AsOfDate` | Snapshot date of FOIA release | Cite exact currency of data |
| `BorrName` / `BorrStreet` / `BorrCity` / `BorrState` | Legal borrower name & project address | Match entity + street address (catches prior owners & failed buyers) |
| `BankName` / `BankCity` / `BankState` | Originating SBA lender | Cross-check against UCC-1 Secured Party |
| `GrossApproval` | Total SBA 7(a) loan approved ($) | Core input to back-solve total project cost & purchase price |
| `SBAGuaranteedApproval` | SBA-guaranteed portion ($) | Typically 75% (> $150K) or 85%–90% in certain programs |
| `ApprovalDate` / `FirstDisbursementDate` | Key deal closing milestones | Confirms closing window (often 30–75 days after entity formation) |
| `InitialInterestRate` / `FixedorVariableInterestInd` | Starting rate & `F`/`V` flag | Critical for `PMT()` and variable-rate stress testing |
| `TermInMonths` | Amortization term | Usually `120` (10 yrs) for business acquisition w/o real estate |
| `NaicsCode` / `NaicsDescription` | Industry classification | Filters out unrelated tenants at the same address |
| `BusinessAge` | Deal type | Look for `Change of Ownership` |
| `LoanStatus` / `PaidInFullDate` / `ChargeOffDate` | `EXEMPT`, `P I F`, `CANCLD`, `CHGOFF` | Flags cancelled prior attempts, payoffs, and charge-offs |
| `JobsSupported` | Jobs retained/created | Sanity-checks store scale vs. peers |
| `SoldSecMrktInd` | `Y`/`N` sold on secondary market | Confirms funded/securitized closing |

## Implied Purchase Price Back-Solve
$$\text{Implied Total Project Cost} = \frac{\text{GrossApproval}}{\text{LTV}}$$

$$\text{Est. Purchase Price} = \text{Implied Total Project Cost} - \text{Est. Fees \& Working Capital} + \text{Standby Seller Note}$$

- **Typical LTV bounds:** **90%** (10% down — SBA min), **85%**, **80%**, **75%**.
- **Typical fees + working capital:** **$35,000–$75,000**.
- **SBA 7(a) vs. Private Equity:** SBA 7(a) prohibits passive institutional PE
  funds and requires unlimited personal guarantees from every 20%+ owner.
