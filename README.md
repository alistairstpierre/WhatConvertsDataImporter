# WhatConverts Data Importer

Monthly workflow to enrich WhatConverts leads with CRM data (Quotable, Quote Value, Sales Value) so you can send accurate conversion value to Google Ads.

## Project structure

Layout is **per company** under `data/<company>/`:

```
WhatConvertsDataImporter/
├── README.md                 # This file: overview, structure, how to run
├── enrich_leads.py           # Main script: reads export + CRM CSVs, writes minimal update CSV(s)
├── update_leads_api.py       # Optional: update leads via WhatConverts API (no CSV upload)
├── dry_run_enrich.py         # Dry run: prints first N leads + CRM-matched leads for spot-check
├── .env                      # Your API credentials (copy from .env.example); not committed
├── .env.example              # Template for .env
└── data/
    ├── api_request_log.txt   # Daily API request count (created by update_leads_api.py)
    └── <company>/            # e.g. azcctv — one folder per client/company
        ├── whatconverts/     # WhatConverts export CSV(s) go here
        │   └── lead_export_*.csv
        ├── output/           # Enriched CSV(s) written here (Lead ID, Quote Value, Sales Value, Quotable)
        │   └── lead_import_enriched_*.csv
        ├── "CCTV Client List.csv"
        ├── "AZ CCTV - Estimates.csv"
        └── "AZ CCTV - Invoices.csv"
```

## How it works

- **Matching (cascading)**: A lead is resolved to a CRM contact in this order, with a **match confidence** so you can spot-check or filter:
  1. **Email** (normalized, case-insensitive) → **100%** — from Client List, or directly from Estimates/Invoices.
  2. **Name** (Contact Name vs Client List Name, normalized) → **85%** — resolved via Client List to get that contact’s email, then quote/sale from Estimates/Invoices.
  3. **Phone** (digits, last 10 for US) → **95%** — resolved via Client List to get that contact’s email, then quote/sale from Estimates/Invoices.
- **Values**: **Sales Value** = sum of Invoices `Total Amount`. **Quotable** = yes if the contact has at least one estimate or invoice; **pending** if the lead has no quote/invoice and is within 2 weeks of the **latest lead date in the export file**; **no** if older than that with no quote/invoice. **Quote Value** = sum of Estimates when present, else invoice total as proxy.
- **One lead per contact**: Only one lead per contact gets CRM value (no double-counting). **Prefer the Unique (first) lead**; if that Unique lead is **older than 3 months**, the **most recent** lead (Unique or Repeat) for that contact gets the value instead.
- **Output**: Minimal update CSV only: **Lead ID**, **Quote Value**, **Sales Value**, **Quotable**. Only leads that were enriched (matched to CRM) are included. No template; upload in WhatConverts as “Update Leads” and match by Lead ID.

## Monthly steps

1. **Per company**: Export leads from WhatConverts into `data/<company>/whatconverts/` (e.g. `data/azcctv/whatconverts/`). Put **Client List**, **Estimates**, and **Invoices** in `data/<company>/`.
2. Run: `python enrich_leads.py [company]` (default company: `azcctv`). The script uses the latest CSV in `data/<company>/whatconverts/` and writes to `data/<company>/output/`.
3. **Update leads** (choose one):
   - **CSV import**: Upload the generated CSV(s) from `data/<company>/output/` in WhatConverts: **Update Leads → Import/Update Leads**. Use **Lead ID** for matching. (WhatConverts may charge per lead for this.)
   - **API (no CSV)**: Run `python update_leads_api.py --company azcctv` to update via the WhatConverts API; see [Updating without CSV import](#updating-without-csv-import) below.

## Updating without CSV import

If you want to avoid the per-lead cost of the CSV “Update Leads” import, you have two options:

### Option A: WhatConverts API

WhatConverts has an **Edit Lead** API (`POST /api/v1/leads/{lead_id}`) that can set `quotable`, `quote_value`, and `sales_value`. The script **`update_leads_api.py`** reads your minimal CSV and calls this endpoint for each row.

- **Setup**: In WhatConverts go to **Integrations → API Keys**, generate a **Profile API key** (token + secret). Put them in a **`.env`** file in the project root (copy from `.env.example`): `WHATCONVERTS_API_TOKEN=...` and `WHATCONVERTS_API_SECRET=...`. The script loads `.env` automatically; no extra packages needed.
- **Run**: `python update_leads_api.py [--company azcctv]` (uses the latest `lead_import_enriched_*.csv` in `data/<company>/output/`). Use `--dry-run` to preview.
- **Billing**: It’s not documented whether API edits are charged like CSV import. Run a small test and check **Billing → Charges** to see if anything appears.

### Option B: Skip updating WhatConverts

Use the enriched data only for reporting (e.g. in a spreadsheet or BI tool). To get conversion value into **Google Ads** for optimization without re-importing into WhatConverts, use **Google Ads** directly:

- **Enhanced Conversions for Leads** or **Offline conversion import** in Google Ads (e.g. via Google Ads Data Manager or API), matching leads by GCLID or hashed lead data and uploading conversion value there. Then WhatConverts is not updated and no lead-import cost.

## Scripts

| File | Purpose |
|------|--------|
| `enrich_leads.py` | Reads WhatConverts export + Client List + Estimates + Invoices; matches by email → name → phone; outputs minimal CSV(s) with Lead ID, Quote Value, Sales Value, Quotable (only enriched leads). One lead per contact (Unique preferred; if Unique >3mo old, most recent gets value). |
| `update_leads_api.py` | Optional: reads minimal CSV from `data/<company>/output/` and updates each lead via WhatConverts Edit Lead API. Use `--company azcctv`. Tracks daily API usage in `data/api_request_log.txt` (1000 requests/day limit). |
| `dry_run_enrich.py` | Prints first N leads and N CRM-matched leads to the console with match method and confidence for spot-checking. |

## Requirements

- Python 3.6+ (no extra packages; uses only the standard library).

## WhatConverts import notes

- **Quote Value** and **Sales Value**: numbers only, no currency symbol (e.g. `2499.19`).
- **Quotable**: `yes` or `no` (lowercase).
- Matching: **Lead ID** is recommended for updates. Include it in the export and in the script output.
