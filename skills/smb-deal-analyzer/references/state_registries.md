# State Registries, UCC & Public Record Playbook

> **Golden Rule:** Check **one portal at a time**. The instant ANY bot check
> (Cloudflare Turnstile, Google reCAPTCHA, Imperva/hCaptcha) appears, **stop
> immediately** and alert the user with the exact URL and search term to enter.
> Never solve or bypass bot checks.

## 1. Washington State

### WA Secretary of State — Corporations & Charities (CCFS)
- **URL:** `https://ccfs.sos.wa.gov/#/BusinessSearch`
- **Bot protection:** Uses **Cloudflare Turnstile** on searches — pause for
  the user to complete verification if prompted. If WA SOS displays the
  **"System verification in progress, please wait."** popup with a green
  **OK** button (triggered by back-to-back searches), stop immediately and ask
  the user to click **OK** once Cloudflare shows **Success!**.
- **Search by:** Exact **UBI number** (no spaces/hyphens) or **exact legal
  entity name**. **Do not** run broad personal-name/governor searches for
  common names (e.g., `"Eric Lee"`, `"John Smith"`) unless explicitly asked—they
  match 40+ unrelated companies and trigger Turnstile rate-limit popups. Check
  **both Active and Inactive/Dissolved** records for the target address/entity.
- **Extract:** Exact Business Name, UBI, Business Type (`WA PROFIT CORPORATION`
  vs. `FOREIGN`), Formation Date, Status, Expiration Date, Jurisdiction (WA vs.
  DE/CA), Principal Office & Mailing Address, Registered Agent, **all Governors
  / Officers**, and Filing History dates.
- **Filing History PDFs & new tabs:** Under *View Documents*, **skip
  `CONFIRMATION LETTER` rows by default** (they are payment/submission receipts,
  not officer/ownership filings—check them only if the fulfilled report is
  missing or receipt proof is specifically needed). Only inspect
  `AMENDED ANNUAL REPORT - FULFILLED`, `INITIAL REPORT`, or
  `CERTIFICATE OF FORMATION` when verifying a governor change. Clicking a PDF
  icon opens a **new tab or download**; switch to the new tab if accessible,
  or immediately ask the user to open/share the PDF rather than stalling.
- **Note:** A prior owner LLC remaining `ACTIVE` post-sale is normal (taxes,
  401(k) wind-down, or seller note).

### WA Dept. of Licensing — UCC Online Search
- **URL:** `https://fortress.wa.gov/dol/ucc/search.aspx`
- **Bot protection:** Uses **Google reCAPTCHA** on Step 1 → pause immediately
  for the user to click Continue and verify.
- **Steps:** *Browse names* → *Search name of a debtor that is an organization*
  → enter legal entity name (also retry without `INC.` / `LLC` punctuation).
- **Critical check (new tabs & Paper Records):**
  - Clicking a PDF icon opens **`filingDetail.aspx` in a new tab** (not the
    same tab!). Switch to that newly opened tab if accessible; if it triggers a
    file download that cannot be previewed inline, ask the user to share the
    downloaded PDF path rather than stalling on Step 4.
  - Inspect **EVERY row** in the table, including **`Paper Record`** entries
    without downloadable PDFs! Bank/SBA acquisition liens often appear only as
    `Paper Record` rows.
- **Separate lien types:** Equipment lessor (copier/POS lease assumption via
  UCC-3) vs. Bank / Credit Union (blanket acquisition-loan lien).

### WA Dept. of Revenue — Business Lookup
- **Current URL:** `https://secure.dor.wa.gov/gteunauth/_/` *(Note: older
  `/gteunauthenticated/_/` URL redirects to a login error — do not use!)*
- **Bot protection:** Uses **Google reCAPTCHA** → pause immediately for user.
- **Use for:** Resolving a DBA/trade name + street address to active & past
  UBIs and checking whether the buyer owns multiple WA storefronts.

---

## 2. California & Federal Cross-Checks

### California Secretary of State — bizfile Online
- **URL:** `https://bizfileonline.sos.ca.gov/search/business`
- **Bot protection:** **Imperva + hCaptcha**. Even *after* a user clears the
  initial hCaptcha and loads `"Business Search"`, automated backend POST
  requests (`/api/Records/businesssearch`) frequently return **HTTP 429
  (`errorCode: "15"`)**. Do **not** retry repeatedly—immediately ask the user
  to type the exact entity name (and principal's last name) in their open tab
  and report back the result.

### SEC EDGAR — Form D Check
- **URL:** `https://www.sec.gov/edgar/search/`
- **Use for:** Checking whether the buyer raised outside private-equity or
  search-fund equity under Regulation D. Zero Form D filings + single individual
  governor + SBA 7(a) loan strongly indicates a solo/family buyer.

### Prior-Owner History Sources (No Captcha!)
- **Local newspaper archives** (e.g., `"<Business Name>" "<City>" "purchased"
  OR "new owners" OR "retired"`), **BBB profiles** (`bbb.org` founding year &
  listed principals — note BBB can lag behind recent sales!), and **DOL Form
  5500** 401(k) directories (e.g., `fiduciarysignal.com` / `planoptica.com`) to
  confirm employee headcount and active years of prior LLCs.
- **Mailing address check:** Look up the principal's mailing address on
  Zillow/Redfin to distinguish a **single-family home** from a **commercial PE
  office suite**.
- **Career directory check:** Distinguish carefully between a buyer *working
  at* a real estate/PE firm vs. that firm *owning* the acquisition vehicle.
