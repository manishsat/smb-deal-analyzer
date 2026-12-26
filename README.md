# SMB Deal Analyzer

Research who bought a small business, whether the buyer is an individual operator or a private equity firm, how the purchase was financed (using free public U.S. SBA 7(a) FOIA loan records and state business filings), the estimated purchase price, loan safety cushion (DSCR), and the last two prior owners — generating a plain-English **PDF, Word (`.docx`), HTML, and Markdown** report.

**Zero API keys. Zero `pip` installs.** Runs on Python 3.10+ standard library only.

---

## Install

Choose **one** install method per machine to avoid duplicate entries.

| Platform | Install Command / Method |
| :--- | :--- |
| **Codex, Cursor, Copilot, Gemini CLI, Windsurf, Cline, + 50 [Agent Skills](https://agentskills.io) hosts** | `npx skills add manishsat/smb-deal-analyzer -g` *(add `-a codex`, `-a cursor`, `-a gemini-cli`, or `-a claude-code` to target one host)* |
| **Claude Code** *(auto-updates via marketplace)* | `/plugin marketplace add manishsat/smb-deal-analyzer`<br>`/plugin install smb-deal-analyzer` |
| **Antigravity** | Copy or clone this repo into `~/.gemini/config/plugins/smb-deal-analyzer/` *(uses root `plugin.json` + `skills/smb-deal-analyzer/`)* |
| **Manual / Developer (symlink)** | `git clone https://github.com/manishsat/smb-deal-analyzer.git`<br>`ln -s "$(pwd)/smb-deal-analyzer/skills/smb-deal-analyzer" ~/.claude/skills/smb-deal-analyzer` *(or `~/.agents/skills/`)* |
| **Standalone Python CLI (no AI agent)** | Run `python3 skills/smb-deal-analyzer/scripts/deal_analyzer.py --help` directly |

---

## Quick Start (Standalone CLI)

All outputs (both JSONs and final reports) should be saved inside a single per-business folder **outside** this repository (for example, `../smb-deal-analyzer-runs/<deal-slug>/`).

```bash
# 1. Search U.S. SBA 7(a) FOIA data (caches FY2020–Present locally for fast reuse)
python3 skills/smb-deal-analyzer/scripts/deal_analyzer.py sba-lookup \
  --query "123 MAIN ST" \
  --query "HARBOR MAIL" \
  --state WA \
  --naics 561431 \
  --limit 25 \
  --output ../smb-deal-analyzer-runs/harbor-mail/sba_hits.json

# 2. Estimate purchase price (75%–90% LTV), monthly loan payment, DSCR & stress tests
python3 skills/smb-deal-analyzer/scripts/deal_analyzer.py model-deal \
  --loan 900000 \
  --rate 0.085 \
  --term-months 120 \
  --sde 250000 \
  --revenue 800000 \
  --fees-wc 50000 \
  --seller-note 0 \
  --output ../smb-deal-analyzer-runs/harbor-mail/model.json

# 3. Render Business Sale & Buyer Report (PDF with page numbers, Word .docx, HTML, MD)
python3 skills/smb-deal-analyzer/scripts/deal_analyzer.py render-report \
  --deal-name "Harbor Mail & Print" \
  --address "123 Main St, Anytown, WA 98001" \
  --buyer "Jane Doe / HARBOR HOLDINGS INC." \
  --buyer-type "Individual buyer (not private equity)" \
  --sba-json ../smb-deal-analyzer-runs/harbor-mail/sba_hits.json \
  --model-json ../smb-deal-analyzer-runs/harbor-mail/model.json \
  --filter-naics 561431 \
  --conclusion "Individual operator (not private equity) acquired the store via Harbor Holdings Inc." \
  --conclusion "Estimated purchase price is ~$950K–$1.15M based on the verified $900K SBA 7(a) loan." \
  --notes-item "Records before 2016 were not reviewed in this report." \
  --format all \
  --output ../smb-deal-analyzer-runs/harbor-mail/Harbor_Mail_Report
```

---

## Repository Structure

```text
smb-deal-analyzer/
├── skills/
│   └── smb-deal-analyzer/          # Shared core used by every platform
│       ├── SKILL.md
│       ├── scripts/
│       │   └── deal_analyzer.py    # Python 3 stdlib CLI (no pip installs)
│       └── references/
│           ├── sba_foia_schema.md
│           └── state_registries.md
├── .claude-plugin/
│   ├── plugin.json                 # Claude Code manifest
│   └── marketplace.json            # Claude Code marketplace manifest
├── .codex-plugin/
│   └── plugin.json                 # OpenAI Codex manifest
├── gemini-extension.json           # Gemini CLI extension manifest
├── plugin.json                     # Antigravity plugin manifest
├── README.md
├── LICENSE
└── .gitignore
```

## Notes & Privacy

- **Local only:** No telemetry or tracking. Downloaded SBA FOIA CSVs cache locally in `~/.cache/smb-deal-analyzer/` for fast repeat searches (no external server receives your deal list).
- **PDF & Word export:** Uses local Google Chrome/Chromium (headless print-to-PDF) and macOS `textutil` (for `.docx`). On systems without Chrome or `textutil`, it automatically keeps the clean printable `.html` and `.md` reports.
- **CAPTCHA / bot-check policy:** Public state portals (SOS/UCC/DOR) may display CAPTCHAs; the skill pauses and prompts the user to verify manually rather than attempting to bypass bot checks.
- **Facts vs. estimates:** SBA FOIA records report the **loan amount**, not the signed purchase agreement. Reports clearly label government-filed **facts** separately from LTV back-solved **estimates**.

## License

MIT — see [LICENSE](LICENSE).
