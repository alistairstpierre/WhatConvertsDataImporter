# Optional: update WhatConverts leads via API instead of CSV import.
# Reads the minimal CSV produced by enrich_leads.py and calls the Edit Lead endpoint
# (POST /api/v1/leads/{lead_id}) for each row. Use this to avoid per-lead CSV import
# charges if the API is not billed the same way. Requires Profile API key from
# WhatConverts: Integrations -> API Keys -> Generate API Key.
# Credentials: set in .env (WHATCONVERTS_API_TOKEN, WHATCONVERTS_API_SECRET) or env vars.

import csv
import os
import sys
import time
from datetime import date
from pathlib import Path

# Rate limit: 1 req/ms, max 20 concurrent. We do 1 request at a time with 50ms delay = 20 req/sec (well under).
RATE_LIMIT_DELAY_SEC = 0.05
# Profile API key limit: 1000 requests per day. We track usage in api_request_log.txt (legit runs only).
API_DAILY_LIMIT = 1000
USAGE_LOG = "api_request_log.txt"

try:
    import urllib.request
    import urllib.error
    import base64
except ImportError:
    pass

PROJECT_ROOT = Path(__file__).resolve().parent
DATA = PROJECT_ROOT / "data"
DEFAULT_COMPANY = "azcctv"


def _company_output_dir(company: str) -> Path:
    """Where enriched CSVs are written: data/<company>/output/."""
    return DATA / company / "output"


def _usage_log_path():
    """One log for all companies (API limit is per key)."""
    return DATA / USAGE_LOG


def get_todays_usage():
    """Return total API requests logged for today (legit runs only)."""
    path = _usage_log_path()
    if not path.exists():
        return 0
    today = date.today().isoformat()
    total = 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            part = line.split(",")
            if len(part) >= 2 and part[0] == today:
                try:
                    total += int(part[1])
                except ValueError:
                    pass
    return total


def log_usage(requests_this_run: int):
    """Append this run's request count to the daily usage log (legit runs only)."""
    if requests_this_run <= 0:
        return
    path = _usage_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{date.today().isoformat()},{requests_this_run}\n")


def _parse_company_from_argv():
    """Parse --company azcctv from sys.argv."""
    argv = sys.argv
    for i, a in enumerate(argv):
        if a == "--company" and i + 1 < len(argv):
            return argv[i + 1]
    return None


def _load_dotenv():
    """Load .env from project root into os.environ (no extra deps)."""
    env_path = PROJECT_ROOT / ".env"
    if not env_path.exists():
        return
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, _, value = line.partition("=")
                key, value = key.strip(), value.strip()
                if key and value and value != "your_token_here" and value != "your_secret_here":
                    os.environ.setdefault(key, value)


def update_lead(lead_id: str, quote_value: str, sales_value: str, quotable: str, token: str, secret: str) -> bool:
    """POST to Edit Lead API. Returns True on success."""
    url = f"https://app.whatconverts.com/api/v1/leads/{lead_id}"
    try:
        qv = float(quote_value) if quote_value else 0
        sv = float(sales_value) if sales_value else 0
    except ValueError:
        qv, sv = 0, 0
    body = f"quote_value={qv}&sales_value={sv}&quotable={quotable}"
    req = urllib.request.Request(url, data=body.encode("utf-8"), method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    credentials = base64.b64encode(f"{token}:{secret}".encode()).decode()
    req.add_header("Authorization", f"Basic {credentials}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return 200 <= r.status < 300
    except urllib.error.HTTPError as e:
        print(f"  Lead {lead_id}: HTTP {e.code} {e.reason}", file=sys.stderr)
        return False
    except Exception as e:
        print(f"  Lead {lead_id}: {e}", file=sys.stderr)
        return False


def run(company: str = None, csv_path: Path = None, token: str = None, secret: str = None, dry_run: bool = False) -> int:
    """Read minimal CSV and update each lead via API. Returns number updated successfully."""
    _load_dotenv()
    token = token or os.environ.get("WHATCONVERTS_API_TOKEN")
    secret = secret or os.environ.get("WHATCONVERTS_API_SECRET")
    if not token or not secret:
        print("Set WHATCONVERTS_API_TOKEN and WHATCONVERTS_API_SECRET in .env or as env vars (Profile API key from Integrations -> API Keys).", file=sys.stderr)
        return 0
    company = company or DEFAULT_COMPANY
    if csv_path is None:
        out_dir = _company_output_dir(company)
        if not out_dir.exists():
            print(f"No output folder: {out_dir}. Run enrich_leads.py first (e.g. python enrich_leads.py {company}).", file=sys.stderr)
            return 0
        candidates = sorted(out_dir.glob("lead_import_enriched_*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not candidates:
            print(f"No lead_import_enriched_*.csv in {out_dir}. Run enrich_leads.py first.", file=sys.stderr)
            return 0
        csv_path = candidates[0]
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != ["Lead ID", "Quote Value", "Sales Value", "Quotable"]:
            print("CSV must have columns: Lead ID, Quote Value, Sales Value, Quotable", file=sys.stderr)
            return 0
        rows = list(reader)
    rows_to_process = [r for r in rows if (r.get("Lead ID") or "").strip()]
    num_leads = len(rows_to_process)

    if not dry_run and num_leads > 0:
        today_used = get_todays_usage()
        after_run = today_used + num_leads
        if after_run > API_DAILY_LIMIT:
            print(f"WhatConverts API limit: {API_DAILY_LIMIT} requests/day. Today already used: {today_used}. This run would add {num_leads} → {after_run}. Aborting.", file=sys.stderr)
            return 0
        remaining = API_DAILY_LIMIT - today_used - num_leads
        print(f"API usage today: {today_used} (this run: {num_leads}). After run: {today_used + num_leads} / {API_DAILY_LIMIT}. Remaining today: {remaining}.")

    ok = 0
    requests_made = 0
    for row in rows_to_process:
        lead_id = (row.get("Lead ID") or "").strip()
        if dry_run:
            print(f"  [dry run] {lead_id} -> quote={row.get('Quote Value')} sales={row.get('Sales Value')} quotable={row.get('Quotable')}")
            ok += 1
            continue
        if update_lead(
            lead_id,
            row.get("Quote Value", ""),
            row.get("Sales Value", ""),
            (row.get("Quotable") or "not_set").strip().lower(),
            token,
            secret,
        ):
            ok += 1
        requests_made += 1
        time.sleep(RATE_LIMIT_DELAY_SEC)

    if not dry_run and requests_made > 0:
        log_usage(requests_made)
        print(f"Logged {requests_made} requests for today. Total today: {get_todays_usage()} / {API_DAILY_LIMIT}.")
    return ok


if __name__ == "__main__":
    dry = "--dry-run" in sys.argv
    company = _parse_company_from_argv()
    n = run(company=company, dry_run=dry)
    print(f"Updated {n} leads via API.")
    if dry:
        print("Run without --dry-run to apply updates.")
