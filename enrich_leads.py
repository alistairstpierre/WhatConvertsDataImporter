# Enriches WhatConverts lead export with Quotable, Quote Value, and Sales Value from CRM
# (Client List, Estimates, Invoices). Matches leads to CRM by email first, then name, then
# phone, with match confidence (100% / 95% / 85%). One lead per contact gets value
# (Unique preferred; if Unique >3mo old, most recent lead gets value).

import csv
import re
import sys
from pathlib import Path
from datetime import datetime, timedelta

MONTHS_CUTOFF = 3
# Leads with no quote/invoice: use "pending" if within this many days of the latest lead date in the file; else "no".
DAYS_PENDING = 14

DATA = Path(__file__).resolve().parent / "data"
DEFAULT_COMPANY = "azcctv"
# Per-company default filenames (inside data/<company>/)
CLIENT_LIST_FNAME = "CCTV Client List.csv"
ESTIMATES_FNAME = "AZ CCTV - Estimates.csv"
INVOICES_FNAME = "AZ CCTV - Invoices.csv"
# Minimal update CSV: only Lead ID + the 3 values we update
UPDATE_HEADER = ["Lead ID", "Quote Value", "Sales Value", "Quotable"]


def _company_dir(company: str) -> Path:
    """Root folder for a company: data/<company>/ (whatconverts/, output/, CRM CSVs)."""
    return DATA / company


def norm_email(s):
    if not s or not isinstance(s, str):
        return ""
    return s.strip().lower()


def norm_name(s):
    """Normalize for name matching: lowercase, collapse spaces, remove punctuation."""
    if not s or not isinstance(s, str):
        return ""
    s = re.sub(r"[^\w\s]", "", s.lower().strip())
    return " ".join(s.split())


def norm_phone(s):
    """Digits only; for US use last 10 if 11+ digits."""
    if not s or not isinstance(s, str):
        return ""
    digits = re.sub(r"\D", "", s)
    if len(digits) >= 10:
        return digits[-10:]
    return digits


def parse_lead_date(s):
    """Parse WhatConverts Date (ISO 8601). Returns naive datetime for comparison, or None."""
    if not s or not isinstance(s, str):
        return None
    s = s.strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except (ValueError, TypeError):
        return None


def build_client_lookups(client_list_path=None):
    """Build email/name/phone -> canonical email from Client List (first occurrence wins)."""
    path = client_list_path or (DATA / DEFAULT_COMPANY / CLIENT_LIST_FNAME)
    email_to_canonical = {}
    name_to_canonical = {}
    phone_to_canonical = {}
    if not path.exists():
        return email_to_canonical, name_to_canonical, phone_to_canonical
    with open(path, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        for row in r:
            email = norm_email(row.get("Email", ""))
            name = norm_name(row.get("Name", ""))
            phone = norm_phone(row.get("Phone", ""))
            if email:
                email_to_canonical[email] = email
            if name and email:
                name_to_canonical.setdefault(name, email)
            if phone and email:
                phone_to_canonical.setdefault(phone, email)
    return email_to_canonical, name_to_canonical, phone_to_canonical


def build_estimates_lookup(est_path: Path = None):
    quote_total = {}
    has_quote = set()
    path = est_path or (DATA / DEFAULT_COMPANY / ESTIMATES_FNAME)
    if not path.exists():
        return quote_total, has_quote
    with open(path, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        for row in r:
            email = norm_email(row.get("Email", ""))
            if not email:
                continue
            try:
                amt = float(row.get("Amount", "0").replace(",", ""))
            except ValueError:
                amt = 0
            quote_total[email] = quote_total.get(email, 0) + amt
            has_quote.add(email)
    return quote_total, has_quote


def build_invoices_lookup(inv_path: Path = None):
    sales_total = {}
    path = inv_path or (DATA / DEFAULT_COMPANY / INVOICES_FNAME)
    if not path.exists():
        return sales_total
    with open(path, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        for row in r:
            email = norm_email(row.get("Email Address", ""))
            if not email:
                continue
            try:
                amt = float(row.get("Total Amount", "0").replace(",", ""))
            except ValueError:
                amt = 0
            sales_total[email] = sales_total.get(email, 0) + amt
    return sales_total


def resolve_lead(lead_email, lead_name, lead_phone, email_to_canonical, name_to_canonical,
                phone_to_canonical, has_quote, sales_total):
    """
    Resolve a lead to a canonical CRM email and match confidence.
    Order: email (100%) -> name (85%) -> phone (95%).
    Returns (canonical_email, match_method, confidence) or (None, "", 0).
    """
    lead_email = norm_email(lead_email or "")
    lead_name = norm_name(lead_name or "")
    lead_phone = norm_phone(lead_phone or "")

    if lead_email:
        if lead_email in email_to_canonical:
            return email_to_canonical[lead_email], "email", 100
        if lead_email in has_quote or lead_email in sales_total:
            return lead_email, "email", 100
    if lead_name and lead_name in name_to_canonical:
        return name_to_canonical[lead_name], "name", 85
    if lead_phone and lead_phone in phone_to_canonical:
        return phone_to_canonical[lead_phone], "phone", 95
    return None, "", 0


def run(company: str = None, wc_path: Path = None, client_list_path: Path = None, est_path: Path = None, inv_path: Path = None, out_dir: Path = None):
    company = company or DEFAULT_COMPANY
    root = _company_dir(company)
    client_list_path = client_list_path or root / CLIENT_LIST_FNAME
    est_path = est_path or root / ESTIMATES_FNAME
    inv_path = inv_path or root / INVOICES_FNAME
    out_dir = out_dir or root / "output"
    if wc_path is None:
        wc_dir = root / "whatconverts"
        if not wc_dir.exists():
            raise FileNotFoundError(f"No export folder: {wc_dir}. Put WhatConverts export CSV in data/{company}/whatconverts/.")
        candidates = sorted(wc_dir.glob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not candidates:
            raise FileNotFoundError(f"No CSV in {wc_dir}. Export leads from WhatConverts into that folder.")
        wc_path = candidates[0]
    wc_path = Path(wc_path)

    email_to_canonical, name_to_canonical, phone_to_canonical = build_client_lookups(client_list_path)
    quote_total, has_quote = build_estimates_lookup(est_path)
    sales_total = build_invoices_lookup(inv_path)

    with open(wc_path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        section_row = next(reader)  # [Leads], [Call Details], ...
        headers = next(reader)
        rows = list(reader)

    lead_id_ix = headers.index("Lead ID")
    contact_name_ix = headers.index("Contact Name")
    email_ix = headers.index("Email Address")
    phone_ix = headers.index("Phone Number")
    status_ix = headers.index("Status")
    date_ix = headers.index("Date")
    quote_val_ix = headers.index("Quote Value")
    sales_val_ix = headers.index("Sales Value")
    quotable_ix = headers.index("Quotable")

    cutoff = datetime.now() - timedelta(days=MONTHS_CUTOFF * 30)
    contact_leads = {}  # canonical_email -> [(lead_id, is_unique, date), ...]

    for row in rows:
        if len(row) <= max(lead_id_ix, email_ix, status_ix, date_ix):
            continue
        lead_email = row[email_ix].strip() if email_ix < len(row) else ""
        lead_name = row[contact_name_ix].strip() if contact_name_ix < len(row) else ""
        lead_phone = row[phone_ix].strip() if phone_ix < len(row) else ""
        canonical_email, _, _ = resolve_lead(
            lead_email, lead_name, lead_phone,
            email_to_canonical, name_to_canonical, phone_to_canonical,
            has_quote, sales_total,
        )
        if not canonical_email:
            continue
        lead_id = row[lead_id_ix].strip()
        is_unique = row[status_ix].strip().lower() == "unique"
        dt = parse_lead_date(row[date_ix].strip() if date_ix < len(row) else "")
        contact_leads.setdefault(canonical_email, []).append((lead_id, is_unique, dt or datetime.min))

    chosen_lead_ids = set()
    for canonical_email, lead_list in contact_leads.items():
        if canonical_email not in has_quote and canonical_email not in sales_total:
            continue
        unique_lead = next((t for t in lead_list if t[1]), None)
        if unique_lead and unique_lead[2] >= cutoff:
            chosen_lead_ids.add(unique_lead[0])
        else:
            most_recent = max(lead_list, key=lambda t: t[2])
            chosen_lead_ids.add(most_recent[0])

    # Pending cutoff = 2 weeks before the latest lead date in the file (not "now")
    latest_lead_date = None
    for row in rows:
        if len(row) <= date_ix:
            continue
        dt = parse_lead_date(row[date_ix].strip() if date_ix < len(row) else "")
        if dt and (latest_lead_date is None or dt > latest_lead_date):
            latest_lead_date = dt
    cutoff_pending = (latest_lead_date - timedelta(days=DAYS_PENDING)) if latest_lead_date else datetime.min

    out_dir.mkdir(parents=True, exist_ok=True)
    base_name = f"lead_import_enriched_{datetime.now().strftime('%Y%m%d_%H%M')}"
    LIMIT_PER_FILE = 500
    written = []

    # Build lead_id -> (quotable, quote_val_str, sale_val_str) for each row
    updates = {}
    for row in rows:
        if len(row) <= max(lead_id_ix, email_ix, status_ix):
            continue
        lead_id = row[lead_id_ix].strip()
        email_raw = row[email_ix].strip() if email_ix < len(row) else ""
        lead_name = row[contact_name_ix].strip() if contact_name_ix < len(row) else ""
        phone = row[phone_ix].strip() if phone_ix < len(row) else ""

        canonical_email, _, _ = resolve_lead(
            email_raw, lead_name, phone,
            email_to_canonical, name_to_canonical, phone_to_canonical,
            has_quote, sales_total,
        )
        gets_value = lead_id in chosen_lead_ids and canonical_email
        lead_dt = parse_lead_date(row[date_ix].strip() if date_ix < len(row) else "")

        if gets_value:
            quotable = "yes" if (canonical_email in has_quote or canonical_email in sales_total) else "no"
            quote_val = quote_total.get(canonical_email, 0) or sales_total.get(canonical_email, 0)
            sale_val = sales_total.get(canonical_email, 0)
        else:
            quotable = "pending" if (lead_dt and lead_dt >= cutoff_pending) else "no"
            quote_val = 0
            sale_val = 0

        updates[lead_id] = (
            quotable,
            f"{quote_val:.2f}" if quote_val else "0",
            f"{sale_val:.2f}" if sale_val else "0",
        )

    # Minimal update CSV: only Lead ID + Quote Value, Sales Value, Quotable (no template; only rows we're updating)
    update_rows = []
    for row in rows:
        row = list(row)
        lead_id = row[lead_id_ix].strip() if lead_id_ix < len(row) else ""
        if lead_id and lead_id in updates:
            q, qv, sv = updates[lead_id]
            update_rows.append((lead_id, qv, sv, q))

    for i in range(0, len(update_rows), LIMIT_PER_FILE):
        chunk = update_rows[i : i + LIMIT_PER_FILE]
        suffix = f"_{i // LIMIT_PER_FILE + 1}" if len(update_rows) > LIMIT_PER_FILE else ""
        out_path = out_dir / f"{base_name}{suffix}.csv"
        with open(out_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(UPDATE_HEADER)
            for lead_id, qv, sv, q in chunk:
                w.writerow([lead_id, qv, sv, q])
        written.append(out_path)

    return written


if __name__ == "__main__":
    company = sys.argv[1] if len(sys.argv) > 1 else None
    paths = run(company=company)
    for p in paths:
        print(f"Wrote {p}")
    if len(paths) > 1:
        print(f"({len(paths)} files; WhatConverts limit is 500 leads per file. Upload each in order.)")
    print("Upload in WhatConverts: Update Leads -> Import/Update Leads. CSV has Lead ID, Quote Value, Sales Value, Quotable only. Use Lead ID for matching.")
