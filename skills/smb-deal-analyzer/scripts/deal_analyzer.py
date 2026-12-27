#!/usr/bin/env python3
"""CLI helper for the smb-deal-analyzer skill (Python 3 stdlib only).

Subcommands:
  sba-lookup     Auto-discover, locally cache, and search SBA 7(a)/504 FOIA CSVs.
                 Defaults to FY2020-Present only (P0 fast path); pass --all-decades
                 for optional pre-2020 historical scans.
  model-deal     Back-solve implied purchase price, PMT debt service, DSCR & matrices.
  render-report  Render a plain-English Business Sale & Buyer Report as PDF, Word
                 (.docx), HTML, and/or Markdown (zero extra pip packages needed).
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any

SBA_DATASET_PAGE = "https://data.sba.gov/dataset/7a-504-foia"
DEFAULT_CACHE_DIR = os.path.expanduser("~/.cache/smb-deal-analyzer")
USER_AGENT = "smb-deal-analyzer/1.0.3 (+https://data.sba.gov)"
MIN_REQUEST_INTERVAL_SEC = 1.0  # Polite cap: 1 req/sec
_last_request_ts = 0.0

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "google-chrome",
    "chromium",
]

STATUS_EXPLAINED = {
    "EXEMPT": "Active (in good standing)",
    "P I F": "Paid in Full (completely paid off)",
    "PIF": "Paid in Full (completely paid off)",
    "CANCLD": "Cancelled (approved, never funded)",
    "CHGOFF": "Charged Off (defaulted — NOT paid off)",
    "COMMIT": "Committed (approved, pending funding)",
}

RATE_TYPE_EXPLAINED = {
    "V": "variable",
    "F": "fixed",
}


class RateLimitError(RuntimeError):
    """Raised when an upstream endpoint responds with HTTP 429."""


def _polite_open(url: str, timeout: int = 180, max_retries: int = 3):
    """Open URL with 1 req/sec pacing, HTTP 429 handling, and 5xx backoff."""
    global _last_request_ts
    attempt = 0
    while True:
        attempt += 1
        elapsed = time.monotonic() - _last_request_ts
        if elapsed < MIN_REQUEST_INTERVAL_SEC:
            time.sleep(MIN_REQUEST_INTERVAL_SEC - elapsed)
        _last_request_ts = time.monotonic()

        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read(400).decode("utf-8", errors="replace")
            except Exception:
                pass
            if exc.code == 429:
                raise RateLimitError(
                    f"HTTP 429 rate-limited on {url} (limit={MIN_REQUEST_INTERVAL_SEC}s/req). Body: {body}"
                ) from exc
            if 500 <= exc.code < 600 and attempt < max_retries:
                wait = 2 ** (attempt - 1)
                print(f"[retry {attempt}/{max_retries}] HTTP {exc.code} on {url}; sleeping {wait}s", file=sys.stderr)
                time.sleep(wait)
                continue
            raise RuntimeError(f"HTTP {exc.code} fetching {url}: {body}") from exc
        except urllib.error.URLError as exc:
            if attempt < max_retries:
                wait = 2 ** (attempt - 1)
                print(f"[retry {attempt}/{max_retries}] Network error on {url}: {exc}; sleeping {wait}s", file=sys.stderr)
                time.sleep(wait)
                continue
            raise RuntimeError(f"Network error fetching {url}: {exc}") from exc


def discover_sba_csv_urls(program: str = "7a", all_decades: bool = False) -> list[str]:
    """Discover newest SBA FOIA CSV URL(s) from data.sba.gov/dataset/7a-504-foia."""
    with _polite_open(SBA_DATASET_PAGE, timeout=30) as resp:
        page_html = resp.read().decode("utf-8", errors="replace")
    if program == "504":
        pattern = (
            r'https://data\.sba\.gov/sites/default/files/uploaded_resources/FOIA_504_[^"\'\s]+\.csv'
            if all_decades
            else r'https://data\.sba\.gov/sites/default/files/uploaded_resources/FOIA_504_FY2010_Present_asof_\d+\.csv'
        )
    else:
        pattern = (
            r'https://data\.sba\.gov/sites/default/files/uploaded_resources/FOIA_7a_[^"\'\s]+\.csv'
            if all_decades
            else r'https://data\.sba\.gov/sites/default/files/uploaded_resources/FOIA_7a_FY2020_Present_asof_\d+\.csv'
        )
    urls = sorted(set(re.findall(pattern, page_html)), reverse=True)
    if not urls:
        raise RuntimeError(
            f"Could not find FOIA {program} CSV link(s) on {SBA_DATASET_PAGE}. "
            "Pass --csv-url or --csv-path explicitly."
        )
    return urls


def _find_cached_file(cache_dir: str, prefix: str) -> str | None:
    if not os.path.isdir(cache_dir):
        return None
    matches = sorted(
        (os.path.join(cache_dir, f) for f in os.listdir(cache_dir) if f.startswith(prefix) and f.endswith(".csv")),
        reverse=True,
    )
    return matches[0] if matches else None


def _ensure_cached(url: str, cache_dir: str) -> str:
    os.makedirs(cache_dir, exist_ok=True)
    fname = os.path.basename(url)
    target = os.path.join(cache_dir, fname)
    if os.path.exists(target) and os.path.getsize(target) > 0:
        print(f"[cache hit] {target}", file=sys.stderr)
        return target
    tmp = target + ".part"
    print(f"[downloading] {url} -> {target}", file=sys.stderr)
    with _polite_open(url, timeout=300) as resp, open(tmp, "wb") as out:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
    os.replace(tmp, target)
    size_mb = os.path.getsize(target) / (1024 * 1024)
    print(f"[cached] {target} ({size_mb:.1f} MB)", file=sys.stderr)
    return target


def _clean_num_str(val: Any) -> str:
    s = str(val or "").strip()
    if re.fullmatch(r"\d+\.0+", s):
        return str(int(float(s)))
    return s


def _clean_row(row: dict[str, Any]) -> dict[str, Any]:
    int_like = {"TermInMonths", "JobsSupported", "ApprovalFY"}
    cleaned: dict[str, Any] = {}
    for k, v in row.items():
        if v is None:
            continue
        s = str(v).strip()
        if not s:
            continue
        if k in int_like and re.fullmatch(r"\d+\.0+", s):
            cleaned[k] = int(float(s))
        else:
            cleaned[k] = s
    return cleaned


def _write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)


def _scan_csv(path: str, queries: list[str], state_filter: str, naics_filter: str, deep: bool, limit: int):
    matches: list[dict[str, Any]] = []
    scanned = 0
    as_of_date = ""
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            scanned += 1
            if scanned % 100000 == 0:
                print(f"[scanning {os.path.basename(path)}] {scanned:,} rows...", file=sys.stderr)
            if not as_of_date and row.get("AsOfDate"):
                as_of_date = row["AsOfDate"].strip()
            if state_filter and row.get("BorrState", "").strip().upper() != state_filter:
                continue
            if naics_filter and not row.get("NaicsCode", "").strip().startswith(naics_filter):
                continue
            if deep:
                haystack = " ".join(str(v) for v in row.values()).upper()
            else:
                haystack = " | ".join([
                    row.get("BorrName", ""),
                    row.get("BorrStreet", ""),
                    row.get("BorrCity", ""),
                    row.get("BankName", ""),
                ]).upper()
            if any(q in haystack for q in queries):
                matches.append(_clean_row(row))
                if len(matches) >= limit:
                    break
    return matches, scanned, as_of_date


def cmd_sba_lookup(args: argparse.Namespace) -> None:
    queries = [q.strip().upper() for q in args.query if q.strip()]
    if not queries:
        raise SystemExit("At least one non-empty --query is required.")

    state_filter = args.state.strip().upper() if args.state else ""
    naics_filter = args.naics.strip() if args.naics else ""
    cache_dir = os.path.expanduser(args.cache_dir)

    csv_sources: list[tuple[str, str]] = []
    if args.csv_path:
        if not os.path.exists(args.csv_path):
            raise SystemExit(f"CSV path not found: {args.csv_path}")
        csv_sources.append((os.path.abspath(args.csv_path), os.path.abspath(args.csv_path)))
    elif args.csv_url:
        if args.no_cache:
            raise SystemExit("--no-cache requires --csv-path; caching is recommended for fast repeat searches.")
        local_p = _ensure_cached(args.csv_url, cache_dir)
        csv_sources.append((args.csv_url, local_p))
    else:
        if not args.all_decades and not args.no_cache:
            prefix = "FOIA_504_FY2010_Present_" if args.program == "504" else "FOIA_7a_FY2020_Present_"
            cached = _find_cached_file(cache_dir, prefix)
            if cached:
                print(f"[offline cache hit] {cached}", file=sys.stderr)
                csv_sources.append((cached, cached))
        if not csv_sources:
            urls = discover_sba_csv_urls(args.program, all_decades=args.all_decades)
            for u in urls:
                if args.no_cache:
                    raise SystemExit("Pass --cache-dir (default enabled) to store downloaded SBA CSVs safely.")
                local_p = _ensure_cached(u, cache_dir)
                csv_sources.append((u, local_p))

    all_matches: list[dict[str, Any]] = []
    total_scanned = 0
    as_of_date = ""
    sources_used = []
    for label, local_p in csv_sources:
        remaining = args.limit - len(all_matches)
        if remaining <= 0:
            break
        hits, scanned, aod = _scan_csv(local_p, queries, state_filter, naics_filter, args.deep, remaining)
        total_scanned += scanned
        if aod and not as_of_date:
            as_of_date = aod
        for h in hits:
            h["_source_file"] = os.path.basename(local_p)
        all_matches.extend(hits)
        sources_used.append({"source": label, "local_path": local_p, "rows_scanned": scanned, "matches": len(hits)})

    payload = {
        "source": sources_used[0]["source"] if len(sources_used) == 1 else [s["source"] for s in sources_used],
        "sources": sources_used,
        "as_of_date": as_of_date,
        "all_decades": bool(args.all_decades),
        "queries": queries,
        "state_filter": state_filter or None,
        "naics_filter": naics_filter or None,
        "rows_scanned": total_scanned,
        "limit": args.limit,
        "match_count": len(all_matches),
        "truncated_at_limit": len(all_matches) >= args.limit,
        "matches": all_matches,
    }
    _write_json(args.output, payload)
    print(f"Success! Scanned {total_scanned:,} rows across {len(sources_used)} file(s), wrote {len(all_matches)} match(es) to: {args.output}")


def pmt(annual_rate: float, term_months: int, principal: float) -> float:
    if term_months <= 0:
        raise ValueError("term_months must be > 0")
    r = annual_rate / 12.0
    if r == 0:
        return principal / term_months
    return principal * (r * (1 + r) ** term_months) / ((1 + r) ** term_months - 1)


def cmd_model_deal(args: argparse.Namespace) -> None:
    loan = float(args.loan)
    rate = float(args.rate)
    term_months = int(args.term_months)
    sde = float(args.sde)
    revenue = float(args.revenue) if args.revenue else None
    fees_wc = float(args.fees_wc)
    seller_note = float(args.seller_note)

    monthly_pi = pmt(rate, term_months, loan)
    annual_ds = monthly_pi * 12.0
    dscr = sde / annual_ds if annual_ds else 0.0
    cf_after_debt = sde - annual_ds
    total_interest = (annual_ds * (term_months / 12.0)) - loan

    ltv_scenarios = []
    for ltv in (0.90, 0.85, 0.80, 0.75):
        total_project = loan / ltv
        down_payment = total_project - loan
        est_price = total_project - fees_wc + seller_note
        ltv_scenarios.append({
            "ltv": round(ltv, 4),
            "implied_total_project": round(total_project, 2),
            "est_cash_down": round(down_payment, 2),
            "est_fees_and_wc": round(fees_wc, 2),
            "seller_note": round(seller_note, 2),
            "est_purchase_price": round(est_price, 2),
            "implied_sde_multiple": round(est_price / sde, 2) if sde else None,
            "implied_revenue_multiple": round(est_price / revenue, 2) if revenue else None,
        })

    rate_grid = sorted({round(max(0.01, rate + d), 4) for d in (-0.025, -0.015, -0.005, 0.0, 0.01, 0.02)})
    sde_grid = [round(sde * m, 0) for m in (0.80, 0.90, 1.00, 1.10, 1.20)]
    sensitivity = []
    for s in sde_grid:
        row_cf = {}
        row_dscr = {}
        for rt in rate_grid:
            ds = pmt(rt, term_months, loan) * 12.0
            key = f"{rt*100:.1f}%"
            row_cf[key] = round(s - ds, 0)
            row_dscr[key] = round(s / ds, 2) if ds else None
        sensitivity.append({"sde": s, "cash_flow_after_debt": row_cf, "dscr": row_dscr})

    payload = {
        "inputs": {
            "loan": loan,
            "annual_rate": rate,
            "term_months": term_months,
            "sde": sde,
            "revenue": revenue,
            "fees_wc": fees_wc,
            "seller_note": seller_note,
        },
        "debt_service": {
            "monthly_pi": round(monthly_pi, 2),
            "annual_debt_service": round(annual_ds, 2),
            "dscr_pre_owner_comp": round(dscr, 2),
            "annual_cf_after_debt_pre_tax": round(cf_after_debt, 2),
            "total_interest_over_term": round(total_interest, 2),
            "sde_margin_pct": round(sde / revenue, 4) if revenue else None,
        },
        "ltv_scenarios": ltv_scenarios,
        "rate_grid": [f"{rt*100:.1f}%" for rt in rate_grid],
        "sensitivity": sensitivity,
    }
    _write_json(args.output, payload)
    print(f"Success! Wrote deal model to: {args.output}")


def _fmt_usd(val: Any) -> str:
    if val is None or val == "":
        return "N/A"
    try:
        return f"${float(val):,.0f}"
    except Exception:
        return str(val)


def _fmt_date(val: Any) -> str:
    s = str(val or "").strip()
    if not s or s.lower() == "not funded":
        return s or "Not funded"
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%b %-d, %Y")
        except ValueError:
            continue
    return s


def _human_status(row: dict[str, Any]) -> str:
    raw = str(row.get("LoanStatus", "")).strip().upper()
    label = STATUS_EXPLAINED.get(raw, raw or "Unknown")
    if row.get("PaidInFullDate"):
        return f"{label} — {_fmt_date(row['PaidInFullDate'])}"
    if row.get("ChargeOffDate"):
        return f"{label} — {_fmt_date(row['ChargeOffDate'])}"
    return label


def _sba_dataset_label(sba: dict[str, Any], matches: list[dict[str, Any]]) -> str:
    is_504 = any(str(m.get("Program", "")).strip().upper() == "504" for m in matches)
    prog = "504" if is_504 else "7(a)"
    scope = "FY1991–Present" if sba.get("all_decades") else ("FY2010–Present" if is_504 else "FY2020–Present")
    as_of = _fmt_date(sba.get("as_of_date", ""))
    return f"U.S. SBA {prog} Public Loan Dataset ({scope}, as of {as_of})" if as_of else f"U.S. SBA {prog} Public Loan Dataset ({scope})"


def _build_report_data(args: argparse.Namespace) -> dict[str, Any]:
    with open(args.sba_json, "r", encoding="utf-8") as fh:
        sba = json.load(fh)
    with open(args.model_json, "r", encoding="utf-8") as fh:
        mdl = json.load(fh)

    all_matches = sba.get("matches", [])
    excluded_count = 0
    if args.filter_naics:
        prefix = args.filter_naics.strip()
        kept = [m for m in all_matches if str(m.get("NaicsCode", "")).startswith(prefix)]
        excluded_count = len(all_matches) - len(kept)
        matches = kept
    else:
        matches = all_matches

    timeline = []
    if args.timeline_json and os.path.exists(args.timeline_json):
        with open(args.timeline_json, "r", encoding="utf-8") as fh:
            timeline = json.load(fh)

    ds = mdl["debt_service"]
    inp = mdl["inputs"]
    sde_assumed = bool(getattr(args, "sde_assumed", False))
    as_of_display = _fmt_date(sba.get("as_of_date", "")) or "unknown"
    dataset_label = _sba_dataset_label(sba, matches)

    goal_text = args.goal or (
        f"This report explains who recently bought {args.deal_name}"
        f"{f' ({args.address})' if args.address else ''}, whether the buyer is an individual "
        "or a private equity firm, how the purchase was financed (using public SBA loan and "
        "state business records), the estimated purchase price, how much cash flow remains "
        "after loan payments, and who owned the business previously."
    )

    low_p = mdl["ltv_scenarios"][0]["est_purchase_price"]
    high_p = mdl["ltv_scenarios"][2]["est_purchase_price"]
    low_m = mdl["ltv_scenarios"][0]["implied_sde_multiple"]
    high_m = mdl["ltv_scenarios"][2]["implied_sde_multiple"]
    conclusion_bullets: list[str] = []
    if args.conclusion:
        for item in args.conclusion:
            for line in str(item).splitlines():
                line = line.strip().lstrip("-• ").strip()
                if line:
                    conclusion_bullets.append(line)
    else:
        sde_phrase = "assumed annual profit" if sde_assumed else "reported annual profit"
        conclusion_bullets = [
            f"Who bought it: {args.buyer or 'See identified entity above'}.",
            (
                f"Financing & estimated price: The buyer used a verified {_fmt_usd(inp['loan'])} "
                f"SBA 7(a) loan ({inp['annual_rate']*100:.2f}% initial rate, {int(inp['term_months']/12)}-year term). "
                f"Depending on the down payment (10%–20%), the estimated purchase price is "
                f"{_fmt_usd(low_p)} to {_fmt_usd(high_p)} ({low_m:.2f}x–{high_m:.2f}x {sde_phrase})."
            ),
            (
                f"Cash-flow cushion: At {_fmt_usd(inp['sde'])} {sde_phrase}, loan payments take "
                f"{_fmt_usd(ds['annual_debt_service'])}/yr, leaving about "
                f"{_fmt_usd(ds['annual_cf_after_debt_pre_tax'])}/yr before taxes and owner pay "
                f"({ds['dscr_pre_owner_comp']:.2f}x coverage ratio). Lowering the interest rate via "
                "refinancing or growing sales improves that cushion quickly."
            ),
        ]

    notes_items: list[str] = []
    if getattr(args, "notes_item", None):
        for item in args.notes_item:
            for line in str(item).splitlines():
                line = line.strip().lstrip("-• ").strip()
                if line:
                    notes_items.append(line)

    return {
        "title": f"{args.deal_name} — Business Sale & Buyer Report",
        "address": args.address or "N/A",
        "buyer": args.buyer or "N/A",
        "buyer_type": args.buyer_type or "Individual / small-business buyer (verify via state SOS filing)",
        "goal": goal_text,
        "dataset_label": dataset_label,
        "as_of_date": as_of_display,
        "sde_assumed": sde_assumed,
        "inp": inp,
        "ds": ds,
        "ltv_scenarios": mdl["ltv_scenarios"],
        "timeline": timeline,
        "matches": matches,
        "excluded_count": excluded_count,
        "filter_naics": args.filter_naics,
        "rate_grid": mdl["rate_grid"],
        "sensitivity": mdl["sensitivity"],
        "conclusion_bullets": conclusion_bullets,
        "notes_items": notes_items,
        "note": args.note or "",
    }


def _render_markdown(d: dict[str, Any]) -> str:
    inp, ds = d["inp"], d["ds"]
    sde_tag = "Assumed (Not Disclosed)" if d["sde_assumed"] else "Seller / Input"
    sde_label = (
        "Annual Business Profit (SDE, illustrative baseline)"
        if d["sde_assumed"]
        else "Annual Business Profit (SDE, before loan & taxes)"
    )
    lines = [
        f"# {d['title']}",
        "",
        "## Goal of This Report",
        "",
        d["goal"],
        "",
        f"- **Business Address:** {d['address']}",
        f"- **Current Buyer:** {d['buyer']}",
        f"- **Buyer Type:** {d['buyer_type']}",
        f"- **Public Loan Data Source:** {d['dataset_label']}",
        "",
        "## 1. Key Numbers at a Glance (Fact vs. Estimate)",
        "",
        "| Metric | Value | Source Type |",
        "| :--- | :--- | :---: |",
        f"| SBA 7(a) Loan Amount | {_fmt_usd(inp['loan'])} at {inp['annual_rate']*100:.2f}% over {int(inp['term_months']/12)} years ({inp['term_months']} mos) | **Fact (Government Record)** |",
        f"| Estimated Monthly / Annual Loan Payment | {_fmt_usd(ds['monthly_pi'])}/mo ({_fmt_usd(ds['annual_debt_service'])}/yr) | **Calculated** |",
        f"| Total Interest Paid Over {int(inp['term_months']/12)} Years *(if rate stays flat)* | {_fmt_usd(ds['total_interest_over_term'])} | **Calculated** |",
        f"| {sde_label} | {_fmt_usd(inp['sde'])} | **{sde_tag}** |",
        f"| Cash Flow Left After Loan Payments *(pre-tax)* | {_fmt_usd(ds['annual_cf_after_debt_pre_tax'])}/yr | **Calculated** |",
        f"| Safety Cushion Ratio (DSCR) | {ds['dscr_pre_owner_comp']:.2f}x *(makes ${ds['dscr_pre_owner_comp']:.2f} per $1.00 owed)* | **Calculated** |",
    ]
    if ds.get("sde_margin_pct") is not None:
        lines.append(f"| Profit Margin (SDE ÷ {_fmt_usd(inp['revenue'])} sales) | {ds['sde_margin_pct']*100:.1f}% | **Calculated** |")

    lines += [
        "",
        "## 2. Estimated Purchase Price (Back-Solved from Loan Amount)",
        "",
        f"*Because the SBA publishes only the **loan amount** (not the final sale contract), the prices below are estimates based on typical down payments (10%–25%), assuming {_fmt_usd(inp['fees_wc'])} in closing fees/working capital and {_fmt_usd(inp['seller_note'])} in seller financing.*",
    ]
    if d["sde_assumed"]:
        lines += ["", f"*Note: Actual business profit was not publicly disclosed. The Price ÷ Profit multiples below use an illustrative {_fmt_usd(inp['sde'])} baseline only.*"]
    lines += [
        "",
        "| Down Payment / LTV | Total Project Cost | Est. Cash Down | Est. Purchase Price | Price ÷ Profit (SDE) | Price ÷ Revenue |",
        "| :--- | :---: | :---: | :---: | :---: | :---: |",
    ]
    for s in d["ltv_scenarios"]:
        down_pct = (1 - s["ltv"]) * 100
        sm = f"{s['implied_sde_multiple']:.2f}x" if s["implied_sde_multiple"] is not None else "N/A"
        rm = f"{s['implied_revenue_multiple']:.2f}x" if s["implied_revenue_multiple"] is not None else "N/A"
        lines.append(
            f"| {down_pct:.0f}% down ({s['ltv']*100:.0f}% loan) | {_fmt_usd(s['implied_total_project'])} "
            f"| {_fmt_usd(s['est_cash_down'])} | **{_fmt_usd(s['est_purchase_price'])}** | {sm} | {rm} |"
        )

    sec = 3
    if d["timeline"]:
        lines += [
            "",
            f"## {sec}. Ownership History (Who Bought & Sold)",
            "",
            "| Period | Owner / Principal | Company Name (UBI) | Source | Summary |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
        for t in d["timeline"]:
            ent = t.get("entity", "")
            if t.get("ubi"):
                ent += f" ({t['ubi']})"
            lines.append(f"| {t.get('period','')} | {t.get('owner','')} | {ent} | {t.get('source','')} | {t.get('notes','')} |")
        sec += 1

    lines += [
        "",
        f"## {sec}. Public SBA 7(a) Loan Records for This Store",
        "",
        "| Borrower | Lender (State) | Loan Amount | Approved / Funded | Rate & Term | Jobs | Status |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :--- |",
    ]
    for m in d["matches"]:
        lender = f"{m.get('BankName','')} ({m.get('BankState','')})"
        ad = f"{_fmt_date(m.get('ApprovalDate',''))} / {_fmt_date(m.get('FirstDisbursementDate','Not funded'))}"
        rtype = RATE_TYPE_EXPLAINED.get(str(m.get("FixedorVariableInterestInd","")).strip(), "")
        rt = f"{m.get('InitialInterestRate','')}% {rtype}, {_clean_num_str(m.get('TermInMonths'))} mos"
        lines.append(
            f"| {m.get('BorrName','')} | {lender} | {_fmt_usd(m.get('GrossApproval'))} "
            f"| {ad} | {rt} | {_clean_num_str(m.get('JobsSupported')) or '—'} | {_human_status(m)} |"
        )
    if d["excluded_count"]:
        lines += ["", f"*Excluded {d['excluded_count']} unrelated mailbox-tenant record(s) outside NAICS `{d['filter_naics']}`.*"]

    lines += [
        "",
        "**Glossary of SBA Loan Status Terms:**",
        "- **Paid in Full (`P I F`):** Loan was completely paid off (early or on schedule).",
        "- **Charged Off (`CHGOFF`):** **NOT paid off.** The borrower defaulted, and the lender wrote off the remaining unpaid balance as a loss.",
        "- **Cancelled (`CANCLD`):** Loan was approved, never funded, and the deal did not close.",
        "- **Active (`EXEMPT`):** Loan is currently open and in good standing.",
        "- **Committed (`COMMIT`):** Loan is approved and awaiting disbursement (not yet funded).",
        "",
        f"## {sec+1}. Cash Flow Left After Loan Payments — Dollars in Your Pocket Each Year",
        "",
        (
            f"*Illustrative only — actual business profit was not publicly disclosed (modeled around {_fmt_usd(inp['sde'])}).* "
            if d["sde_assumed"] else ""
        ) + "This table answers: **\"How many dollars are left each year after paying the bank?\"** (Annual Profit − Annual Loan Payments, before taxes and owner living expenses. Higher is better.)",
        "",
        "| Annual Profit (SDE) \\ Rate | " + " | ".join(d["rate_grid"]) + " |",
        "| :--- | " + " | ".join([":---:"] * len(d["rate_grid"])) + " |",
    ]
    for row in d["sensitivity"]:
        vals = " | ".join(_fmt_usd(row["cash_flow_after_debt"][rk]) for rk in d["rate_grid"])
        lines.append(f"| {_fmt_usd(row['sde'])} | {vals} |")

    lines += [
        "",
        f"## {sec+2}. Loan Safety Cushion (DSCR) — How Comfortably Profit Covers the Loan",
        "",
        "**What's the difference from the table above?** Section " + str(sec + 1) + " shows **dollars left over**; this table shows a **coverage ratio** (**Annual Profit ÷ Annual Loan Payments**). For example, **1.64x** means for every **$1.00** owed to the bank, the business makes **$1.64**. Banks typically want at least **1.25x–1.50x** so the business has a safety buffer if sales dip or interest rates rise.",
        "",
        "| Annual Profit (SDE) \\ Rate | " + " | ".join(d["rate_grid"]) + " |",
        "| :--- | " + " | ".join([":---:"] * len(d["rate_grid"])) + " |",
    ]
    for row in d["sensitivity"]:
        vals = " | ".join(f"{row['dscr'][rk]:.2f}x" for rk in d["rate_grid"])
        lines.append(f"| {_fmt_usd(row['sde'])} | {vals} |")

    lines += [
        "",
        f"## {sec+3}. Bottom Line / Conclusion",
        "",
    ]
    for b in d["conclusion_bullets"]:
        lines.append(f"- {b}")

    if d["notes_items"] or d["note"]:
        lines += [
            "",
            "### Notes & Limitations",
            "",
        ]
        for n in d["notes_items"]:
            lines.append(f"- {n}")
        if d["note"]:
            lines.append(f"- {d['note']}")

    return "\n".join(lines) + "\n"


def _render_html(d: dict[str, Any]) -> str:
    esc = html.escape
    inp, ds = d["inp"], d["ds"]
    base_sde = round(inp["sde"], 0)
    base_rate = f"{inp['annual_rate']*100:.1f}%"
    sde_tag_html = (
        '<span class="tag tag-input">Assumed (Not Disclosed)</span>'
        if d["sde_assumed"]
        else '<span class="tag tag-input">Seller / Input</span>'
    )
    sde_row_label = (
        "Annual Business Profit (SDE, <em>illustrative baseline</em>)"
        if d["sde_assumed"]
        else "Annual Business Profit (SDE, pre-loan &amp; pre-tax)"
    )

    ltv_rows_html = ""
    for s in d["ltv_scenarios"]:
        down_pct = (1 - s["ltv"]) * 100
        sm = f"{s['implied_sde_multiple']:.2f}x" if s["implied_sde_multiple"] is not None else "N/A"
        rm = f"{s['implied_revenue_multiple']:.2f}x" if s["implied_revenue_multiple"] is not None else "N/A"
        ltv_rows_html += (
            f"<tr><td>{down_pct:.0f}% down ({s['ltv']*100:.0f}% loan)</td>"
            f"<td class='num'>{_fmt_usd(s['implied_total_project'])}</td>"
            f"<td class='num'>{_fmt_usd(s['est_cash_down'])}</td>"
            f"<td class='num strong'>{_fmt_usd(s['est_purchase_price'])}</td>"
            f"<td class='num'>{sm}</td><td class='num'>{rm}</td></tr>"
        )

    sec = 3
    timeline_html = ""
    if d["timeline"]:
        trows = ""
        for t in d["timeline"]:
            ent = esc(t.get("entity", ""))
            if t.get("ubi"):
                ent += f"<br><span class='muted'>UBI: {esc(t['ubi'])}</span>"
            trows += (
                f"<tr><td><strong>{esc(t.get('period',''))}</strong></td>"
                f"<td>{esc(t.get('owner',''))}</td>"
                f"<td>{ent}</td>"
                f"<td class='muted'>{esc(t.get('source',''))}</td>"
                f"<td>{esc(t.get('notes',''))}</td></tr>"
            )
        timeline_html = f"""
        <h2>{sec}. Ownership History (Who Bought &amp; Sold)</h2>
        <table>
          <thead><tr><th>Period</th><th>Owner / Principal</th><th>Company Name</th><th>Source</th><th>Summary</th></tr></thead>
          <tbody>{trows}</tbody>
        </table>"""
        sec += 1

    sba_rows_html = ""
    for m in d["matches"]:
        lender = f"{m.get('BankName','')} ({m.get('BankState','')})"
        ad = f"{_fmt_date(m.get('ApprovalDate',''))} / {_fmt_date(m.get('FirstDisbursementDate','Not funded'))}"
        rtype = RATE_TYPE_EXPLAINED.get(str(m.get("FixedorVariableInterestInd","")).strip(), "")
        rt = f"{m.get('InitialInterestRate','')}% {rtype}, {_clean_num_str(m.get('TermInMonths'))} mos"
        st_raw = str(m.get("LoanStatus", "")).strip().upper()
        badge_cls = "badge-good" if st_raw in ("EXEMPT", "P I F", "PIF") else ("badge-bad" if st_raw == "CHGOFF" else "badge-warn")
        sba_rows_html += (
            f"<tr><td><strong>{esc(m.get('BorrName',''))}</strong></td>"
            f"<td>{esc(lender)}</td>"
            f"<td class='num'>{_fmt_usd(m.get('GrossApproval'))}</td>"
            f"<td>{esc(ad)}</td>"
            f"<td>{esc(rt)}</td>"
            f"<td class='num'>{esc(_clean_num_str(m.get('JobsSupported')) or '—')}</td>"
            f"<td><span class='badge {badge_cls}'>{esc(_human_status(m))}</span></td></tr>"
        )
    excl_note = f"<p class='muted'>Excluded {d['excluded_count']} unrelated mailbox-tenant record(s) outside NAICS {esc(str(d['filter_naics']))}.</p>" if d["excluded_count"] else ""

    cf_hdr = "".join(f"<th class='num'>{esc(r)}</th>" for r in d["rate_grid"])
    cf_rows = ""
    dscr_rows = ""
    for row in d["sensitivity"]:
        is_base_sde = abs(row["sde"] - base_sde) < 1
        cf_cells = ""
        dscr_cells = ""
        for rk in d["rate_grid"]:
            is_base = is_base_sde and rk == base_rate
            cf_v = row["cash_flow_after_debt"][rk]
            ds_v = row["dscr"][rk]
            cf_extra = "low-cell" if cf_v < 0 else ("hi-cell" if cf_v >= ds["annual_debt_service"] * 0.75 else "")
            ds_extra = "low-cell" if ds_v < 1.25 else ("hi-cell" if ds_v >= 1.75 else "")
            cf_cells += f"<td class='num {'base-cell' if is_base else cf_extra}'>{_fmt_usd(cf_v)}</td>"
            dscr_cells += f"<td class='num {'base-cell' if is_base else ds_extra}'>{ds_v:.2f}x</td>"
        lbl_cls = "strong" if is_base_sde else ""
        cf_rows += f"<tr><td class='num {lbl_cls}'>{_fmt_usd(row['sde'])}</td>{cf_cells}</tr>"
        dscr_rows += f"<tr><td class='num {lbl_cls}'>{_fmt_usd(row['sde'])}</td>{dscr_cells}</tr>"

    concl_li = "".join(f"<li>{esc(b)}</li>" for b in d["conclusion_bullets"])
    margin_row = (
        f"<tr><td>Profit Margin (SDE ÷ {_fmt_usd(inp['revenue'])} sales)</td><td class='num'>{ds['sde_margin_pct']*100:.1f}%</td><td><span class='tag tag-calc'>Calculated</span></td></tr>"
        if ds.get("sde_margin_pct") is not None else ""
    )
    assumed_ltv_note = (
        f"<p class='assumed-note'><strong>Note:</strong> Actual business profit was not publicly disclosed. The <em>Price &divide; Profit</em> multiples below use an illustrative {_fmt_usd(inp['sde'])} baseline only.</p>"
        if d["sde_assumed"] else ""
    )
    assumed_sens_note = (
        f"<p class='assumed-note'><strong>Illustrative only:</strong> Actual business profit (SDE) was not publicly disclosed; this grid is centered on an assumed {_fmt_usd(inp['sde'])} annual profit.</p>"
        if d["sde_assumed"] else ""
    )

    notes_all = list(d["notes_items"])
    if d["note"]:
        notes_all.append(d["note"])
    notes_html = ""
    if notes_all:
        notes_li = "".join(f"<li>{esc(n)}</li>" for n in notes_all)
        notes_html = f"""
        <div class="notes-box">
          <h3>Notes &amp; Limitations</h3>
          <ul>{notes_li}</ul>
        </div>"""

    css_title = d["title"].replace("\\", "\\\\").replace('"', '\\"')
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{esc(d['title'])}</title>
<style>
  @page {{
    size: letter;
    margin: 0.44in 0.46in 0.62in 0.46in;
    @bottom-left {{
      content: "{css_title}";
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      font-size: 7.4pt;
      color: #64748b;
      border-top: 0.5pt solid #cbd5e1;
      padding-top: 5px;
      vertical-align: top;
      text-align: left;
    }}
    @bottom-center {{
      content: "";
      border-top: 0.5pt solid #cbd5e1;
      padding-top: 5px;
    }}
    @bottom-right {{
      content: "Page " counter(page) " of " counter(pages);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      font-size: 7.4pt;
      color: #64748b;
      border-top: 0.5pt solid #cbd5e1;
      padding-top: 5px;
      vertical-align: top;
      text-align: right;
      white-space: nowrap;
    }}
  }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; color: #1e293b; font-size: 9.1pt; line-height: 1.38; margin: 0; padding: 0; }}
  .keep-together {{ break-inside: avoid; page-break-inside: avoid; }}
  .hero {{ background: #1b365d; color: #fff; padding: 15px 19px; border-radius: 6px; margin-bottom: 11px; }}
  .hero h1 {{ margin: 0 0 4px 0; font-size: 16pt; font-weight: 700; letter-spacing: -0.2px; }}
  .hero .sub {{ font-size: 9pt; color: #dbeafe; margin: 0; }}
  .goal-box {{ background: #eff6ff; border-left: 4px solid #1b365d; padding: 8px 12px; border-radius: 4px; margin-bottom: 10px; }}
  .goal-box h2 {{ margin: 0 0 3px 0; font-size: 10pt; border: none; padding: 0; color: #1b365d; }}
  .meta-grid {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 11px; }}
  .meta-card {{ flex: 1 1 22%; background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 4px; padding: 6px 9px; }}
  .meta-card .k {{ font-size: 7.2pt; text-transform: uppercase; color: #64748b; letter-spacing: 0.4px; font-weight: 600; }}
  .meta-card .v {{ font-size: 8.8pt; font-weight: 600; color: #0f172a; margin-top: 2px; }}
  h2 {{ font-size: 11pt; color: #1b365d; border-bottom: 1.5px solid #1b365d; padding-bottom: 2px; margin: 13px 0 6px 0; page-break-after: avoid; }}
  h3 {{ font-size: 9.2pt; color: #334155; margin: 0 0 4px 0; }}
  p {{ margin: 3px 0 6px 0; }}
  table {{ width: 100%; border-collapse: collapse; margin: 5px 0 8px 0; font-size: 8.2pt; page-break-inside: avoid; }}
  th {{ background: #1b365d; color: #fff; padding: 5px 6px; text-align: left; font-weight: 600; border: 1px solid #1b365d; }}
  td {{ padding: 4.5px 6px; border: 1px solid #cbd5e1; vertical-align: top; }}
  tbody tr:nth-child(even) {{ background: #f8fafc; }}
  .num {{ text-align: right; white-space: nowrap; }}
  .strong {{ font-weight: 700; color: #0f172a; }}
  .muted {{ color: #475569; font-size: 7.9pt; }}
  .assumed-note {{ background: #fffbeb; border: 1px solid #fde68a; border-radius: 4px; padding: 5px 8px; font-size: 7.9pt; color: #92400e; margin: 4px 0 6px 0; }}
  .base-cell {{ background: #fef3c7 !important; font-weight: 700; color: #92400e; }}
  .low-cell {{ background: #fee2e2 !important; color: #991b1b; }}
  .hi-cell {{ background: #dcfce7 !important; color: #166534; }}
  .tag, .badge {{ display: inline-block; padding: 1px 6px; border-radius: 3px; font-size: 7.4pt; font-weight: 600; }}
  .tag-fact, .badge-good {{ background: #dcfce7; color: #166534; }}
  .tag-calc {{ background: #e0f2fe; color: #075985; }}
  .tag-input, .badge-warn {{ background: #fef3c7; color: #92400e; }}
  .badge-bad {{ background: #fee2e2; color: #991b1b; }}
  .glossary {{ background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 4px; padding: 6px 11px; font-size: 7.9pt; margin: 5px 0 8px 0; }}
  .glossary ul {{ margin: 2px 0 0 15px; padding: 0; }}
  .glossary li {{ margin-bottom: 1.5px; }}
  .conclusion {{ background: #ecfdf5; border-left: 4px solid #15803d; border-radius: 4px; padding: 9px 13px; margin-top: 6px; page-break-inside: avoid; }}
  .conclusion ul {{ margin: 3px 0 0 16px; padding: 0; }}
  .conclusion li {{ margin-bottom: 4px; }}
  .notes-box {{ background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 4px; padding: 8px 12px; margin-top: 9px; font-size: 8.1pt; color: #334155; page-break-inside: avoid; }}
  .notes-box ul {{ margin: 3px 0 0 15px; padding: 0; }}
  .notes-box li {{ margin-bottom: 3px; }}
  .footer {{ margin-top: 11px; font-size: 7.4pt; color: #64748b; border-top: 1px solid #cbd5e1; padding-top: 5px; }}
</style>
</head>
<body>
  <div class="hero">
    <h1>{esc(d['title'])}</h1>
    <p class="sub">{esc(d['address'])} &nbsp;|&nbsp; Public Records as of {esc(d['as_of_date'])}</p>
  </div>

  <div class="goal-box">
    <h2>Goal of This Report</h2>
    <p>{esc(d['goal'])}</p>
  </div>

  <div class="meta-grid">
    <div class="meta-card"><div class="k">Current Buyer</div><div class="v">{esc(d['buyer'])}</div></div>
    <div class="meta-card"><div class="k">Buyer Type</div><div class="v">{esc(d['buyer_type'])}</div></div>
    <div class="meta-card"><div class="k">Verified SBA Loan</div><div class="v">{_fmt_usd(inp['loan'])} ({inp['annual_rate']*100:.2f}% / {int(inp['term_months']/12)} yrs)</div></div>
  </div>

  <h2>1. Key Numbers at a Glance (Fact vs. Estimate)</h2>
  <table>
    <thead><tr><th>Metric</th><th class="num">Value</th><th>Source Type</th></tr></thead>
    <tbody>
      <tr><td>SBA 7(a) Loan Amount</td><td class="num strong">{_fmt_usd(inp['loan'])} at {inp['annual_rate']*100:.2f}% ({inp['term_months']} mos)</td><td><span class="tag tag-fact">Fact (Gov. Record)</span></td></tr>
      <tr><td>Monthly / Annual Loan Payment</td><td class="num">{_fmt_usd(ds['monthly_pi'])}/mo &nbsp;({_fmt_usd(ds['annual_debt_service'])}/yr)</td><td><span class="tag tag-calc">Calculated</span></td></tr>
      <tr><td>Total Interest Over {int(inp['term_months']/12)} Years <em>(flat rate)</em></td><td class="num">{_fmt_usd(ds['total_interest_over_term'])}</td><td><span class="tag tag-calc">Calculated</span></td></tr>
      <tr><td>{sde_row_label}</td><td class="num">{_fmt_usd(inp['sde'])}</td><td>{sde_tag_html}</td></tr>
      <tr><td>Cash Flow Left After Loan Payments <em>(pre-tax)</em></td><td class="num strong">{_fmt_usd(ds['annual_cf_after_debt_pre_tax'])}/yr</td><td><span class="tag tag-calc">Calculated</span></td></tr>
      <tr><td>Safety Cushion Ratio (DSCR)</td><td class="num strong">{ds['dscr_pre_owner_comp']:.2f}x <span class="muted">(${ds['dscr_pre_owner_comp']:.2f} per $1 owed)</span></td><td><span class="tag tag-calc">Calculated</span></td></tr>
      {margin_row}
    </tbody>
  </table>

  <h2>2. Estimated Purchase Price (Back-Solved from Loan Amount)</h2>
  <p class="muted">Because the SBA publishes only the <strong>loan amount</strong> (not the signed purchase contract), the prices below are estimates based on typical down payments (10%–25%), assuming {_fmt_usd(inp['fees_wc'])} in closing fees/working capital and {_fmt_usd(inp['seller_note'])} in seller financing.</p>
  {assumed_ltv_note}
  <table>
    <thead><tr><th>Down Payment / LTV</th><th class="num">Total Project Cost</th><th class="num">Est. Cash Down</th><th class="num">Est. Purchase Price</th><th class="num">Price ÷ Profit</th><th class="num">Price ÷ Sales</th></tr></thead>
    <tbody>{ltv_rows_html}</tbody>
  </table>

  {timeline_html}

  <div class="keep-together">
  <h2>{sec}. Public SBA 7(a) Loan Records for This Store</h2>
  <table>
    <thead><tr><th>Borrower</th><th>Lender (State)</th><th class="num">Loan Amount</th><th>Approved / Funded</th><th>Rate &amp; Term</th><th class="num">Jobs</th><th>Status</th></tr></thead>
    <tbody>{sba_rows_html}</tbody>
  </table>
  {excl_note}
  <div class="glossary">
    <strong>Glossary of SBA Loan Status Terms:</strong>
    <ul>
      <li><strong>Paid in Full (P I F):</strong> The loan was completely paid off (early or on schedule).</li>
      <li><strong>Charged Off (CHGOFF):</strong> <strong>NOT paid off.</strong> The borrower defaulted and the lender wrote off the remaining unpaid balance as a loss.</li>
      <li><strong>Cancelled (CANCLD):</strong> Loan was approved, never funded, and the deal fell through.</li>
      <li><strong>Active (EXEMPT):</strong> Loan is currently open and in good standing.</li>
      <li><strong>Committed (COMMIT):</strong> Loan is approved and awaiting disbursement (not yet funded).</li>
    </ul>
  </div>
  </div>

  <div class="keep-together">
  <h2>{sec+1}. Cash Flow Left After Loan Payments — Dollars in Your Pocket Each Year</h2>
  {assumed_sens_note}
  <p>This table answers: <strong>&ldquo;How many dollars are left each year after paying the bank?&rdquo;</strong> (Annual Profit minus Annual Loan Payments, before taxes and owner living expenses. Higher is better; yellow cell = current baseline.)</p>
  <table>
    <thead><tr><th class="num">Annual Profit (SDE) / Rate</th>{cf_hdr}</tr></thead>
    <tbody>{cf_rows}</tbody>
  </table>
  </div>

  <div class="keep-together">
  <h2>{sec+2}. Loan Safety Cushion (DSCR) — How Comfortably Profit Covers the Loan</h2>
  <p><strong>How is this different from Section {sec+1}?</strong> Section {sec+1} shows <strong>dollars left over</strong>; this table shows a <strong>safety ratio</strong> (Annual Profit &divide; Annual Loan Payments). For example, <strong>{ds['dscr_pre_owner_comp']:.2f}x</strong> means the business earns <strong>${ds['dscr_pre_owner_comp']:.2f}</strong> for every <strong>$1.00</strong> owed to the bank. Lenders generally look for <strong>1.25x–1.50x or higher</strong> as a cushion against slow months or rate increases.</p>
  <table>
    <thead><tr><th class="num">Annual Profit (SDE) / Rate</th>{cf_hdr}</tr></thead>
    <tbody>{dscr_rows}</tbody>
  </table>
  </div>

  <div class="keep-together">
  <h2>{sec+3}. Bottom Line / Conclusion</h2>
  <div class="conclusion">
    <ul>{concl_li}</ul>
  </div>
  {notes_html}
  </div>

  <div class="footer">Sources: {esc(d['dataset_label'])}, state business &amp; UCC filings, and public records. Estimates and assumptions are clearly labeled above.</div>
</body>
</html>
"""


def _find_chrome() -> str | None:
    for cand in CHROME_CANDIDATES:
        if os.path.isabs(cand) and os.path.exists(cand):
            return cand
        found = shutil.which(cand)
        if found:
            return found
    return None


def cmd_render_report(args: argparse.Namespace) -> None:
    d = _build_report_data(args)
    out_base, ext = os.path.splitext(os.path.abspath(args.output))
    if not ext:
        out_base = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(out_base), exist_ok=True)

    fmt = args.format
    requested = {"pdf", "docx", "html", "md"} if fmt == "all" else {fmt}
    written = []

    if "md" in requested:
        md_path = out_base + ".md"
        with open(md_path, "w", encoding="utf-8") as fh:
            fh.write(_render_markdown(d))
        written.append(md_path)

    need_html = bool(requested & {"html", "pdf", "docx"})
    html_path = out_base + ".html"
    temp_html = False
    if need_html:
        with open(html_path, "w", encoding="utf-8") as fh:
            fh.write(_render_html(d))
        if "html" in requested:
            written.append(html_path)
        else:
            temp_html = True

    if "pdf" in requested:
        chrome = _find_chrome()
        if not chrome:
            print("WARNING: Chrome/Chromium not found; kept HTML version (open in browser → Print → Save as PDF).", file=sys.stderr)
            temp_html = False
            if html_path not in written:
                written.append(html_path)
        else:
            pdf_path = out_base + ".pdf"
            res = subprocess.run(
                [chrome, "--headless=new", "--disable-gpu", "--no-sandbox",
                 "--no-pdf-header-footer", f"--print-to-pdf={pdf_path}", f"file://{html_path}"],
                capture_output=True, text=True, timeout=60,
            )
            if res.returncode != 0 or not os.path.exists(pdf_path):
                raise RuntimeError(f"PDF export failed: {res.stderr or res.stdout}")
            written.append(pdf_path)

    if "docx" in requested:
        textutil = shutil.which("textutil")
        if not textutil:
            print("WARNING: macOS 'textutil' not found; skipped .docx export (HTML is available).", file=sys.stderr)
            temp_html = False
            if html_path not in written:
                written.append(html_path)
        else:
            docx_path = out_base + ".docx"
            res = subprocess.run(
                [textutil, "-convert", "docx", "-output", docx_path, html_path],
                capture_output=True, text=True, timeout=60,
            )
            if res.returncode != 0 or not os.path.exists(docx_path):
                raise RuntimeError(f"DOCX export failed: {res.stderr or res.stdout}")
            written.append(docx_path)

    if temp_html and os.path.exists(html_path):
        os.remove(html_path)

    print("Success! Wrote report file(s): " + ", ".join(written))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="SMB Deal Analyzer CLI (cached SBA 7(a) lookup, back-solve, PDF/DOCX report)")
    sub = p.add_subparsers(dest="command", required=True)

    s1 = sub.add_parser("sba-lookup", help="Search cached SBA 7(a) or 504 FOIA CSV (defaults to FY2020-Present)")
    s1.add_argument("--query", action="append", required=True, help="Case-insensitive substring (repeatable, OR'd)")
    s1.add_argument("--state", help="2-letter borrower state filter (e.g., WA)")
    s1.add_argument("--naics", help="NAICS code prefix filter (e.g., 561431)")
    s1.add_argument("--program", choices=["7a", "504"], default="7a", help="SBA program dataset")
    s1.add_argument("--all-decades", action="store_true", help="Scan all decade CSVs (FY1991-Present); slower first download")
    s1.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR, help="Directory to cache downloaded SBA CSVs")
    s1.add_argument("--no-cache", action="store_true", help="Disable caching (use with --csv-path)")
    s1.add_argument("--csv-url", help="Override auto-discovered data.sba.gov CSV URL")
    s1.add_argument("--csv-path", help="Use explicit local CSV file")
    s1.add_argument("--deep", action="store_true", help="Search all columns instead of borrower/address/bank only")
    s1.add_argument("--limit", type=int, required=True, help="Maximum matches to save (required)")
    s1.add_argument("--output", required=True, help="Output JSON file path")
    s1.set_defaults(func=cmd_sba_lookup)

    s2 = sub.add_parser("model-deal", help="Back-solve purchase price, PMT debt service, DSCR & sensitivity")
    s2.add_argument("--loan", type=float, required=True, help="SBA/bank gross loan amount ($)")
    s2.add_argument("--rate", type=float, required=True, help="Annual interest rate as decimal (e.g., 0.09)")
    s2.add_argument("--term-months", type=int, required=True, help="Amortization term in months (e.g., 120)")
    s2.add_argument("--sde", type=float, required=True, help="Annual Seller's Discretionary Earnings ($)")
    s2.add_argument("--revenue", type=float, help="Optional annual gross revenue ($)")
    s2.add_argument("--fees-wc", type=float, default=55000.0, help="Est. SBA/closing fees + working capital ($)")
    s2.add_argument("--seller-note", type=float, default=0.0, help="Standby seller note ($)")
    s2.add_argument("--output", required=True, help="Output JSON file path")
    s2.set_defaults(func=cmd_model_deal)

    s3 = sub.add_parser("render-report", help="Generate plain-English report as PDF, Word (.docx), HTML, or Markdown")
    s3.add_argument("--deal-name", required=True, help="Business name & city (e.g., 'Harbor Mail & Print (Anytown, WA)')")
    s3.add_argument("--address", help="Store street address")
    s3.add_argument("--buyer", help="Identified buyer / legal entity")
    s3.add_argument("--buyer-type", help="Plain-English classification (e.g., 'Individual buyer (not private equity)')")
    s3.add_argument("--goal", help="Optional custom Goal paragraph for top of report")
    s3.add_argument("--sde-assumed", action="store_true", help="Mark annual profit (SDE) as Assumed (Not Disclosed) instead of Seller / Input")
    s3.add_argument("--conclusion", action="append", help="Short conclusion bullet (repeatable for crisp bullet points)")
    s3.add_argument("--notes-item", action="append", help="Disambiguation or unchecked-record bullet for Notes & Limitations (repeatable)")
    s3.add_argument("--note", help="Optional extra note added under Notes & Limitations")
    s3.add_argument("--sba-json", required=True, help="Path to sba-lookup output JSON")
    s3.add_argument("--model-json", required=True, help="Path to model-deal output JSON")
    s3.add_argument("--filter-naics", help="Exclude unrelated tenant/PMB rows outside this NAICS prefix")
    s3.add_argument("--timeline-json", help="Optional JSON array of ownership-history entries")
    s3.add_argument("--format", choices=["pdf", "docx", "html", "md", "all"], default="all", help="Output format(s); defaults to 'all' (.pdf + .docx + .html + .md)")
    s3.add_argument("--output", required=True, help="Output base path (extension added per --format)")
    s3.set_defaults(func=cmd_render_report)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        args.func(args)
        return 0
    except RateLimitError as exc:
        print(f"RATE LIMIT ERROR: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
