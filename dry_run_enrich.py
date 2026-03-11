# Dry run: enrich N WhatConverts leads with Quotable, Quote Value, Sale Value from CRM.
# Uses same logic as enrich_leads.py: match by email -> name -> phone with confidence;
# Unique preferred, or most recent if Unique >3mo old. Run from project root.
# Usage: python dry_run_enrich.py [company]   (default company: azcctv)

import csv
import sys
from pathlib import Path
from datetime import datetime, timedelta

from enrich_leads import (
    DATA,
    DEFAULT_COMPANY,
    _company_dir,
    CLIENT_LIST_FNAME,
    ESTIMATES_FNAME,
    INVOICES_FNAME,
    build_client_lookups,
    build_estimates_lookup,
    build_invoices_lookup,
    resolve_lead,
    parse_lead_date,
    MONTHS_CUTOFF,
    DAYS_PENDING,
)

DRY_RUN_N = 20


def main():
    company = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_COMPANY
    root = _company_dir(company)
    wc_dir = root / "whatconverts"
    if not wc_dir.exists():
        print(f"No folder: {wc_dir}. Put WhatConverts export in data/{company}/whatconverts/.")
        return
    candidates = sorted(wc_dir.glob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        print(f"No CSV in {wc_dir}.")
        return
    wc_path = candidates[0]
    client_list_path = root / CLIENT_LIST_FNAME
    est_path = root / ESTIMATES_FNAME
    inv_path = root / INVOICES_FNAME

    email_to_canonical, name_to_canonical, phone_to_canonical = build_client_lookups(client_list_path)
    quote_total, has_quote = build_estimates_lookup(est_path)
    sales_total = build_invoices_lookup(inv_path)

    print(f"Company: {company}  Export: {wc_path.name}\n")
    with open(wc_path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        next(reader)
        headers = next(reader)
        lead_id_ix = headers.index("Lead ID")
        contact_name_ix = headers.index("Contact Name")
        email_ix = headers.index("Email Address")
        phone_ix = headers.index("Phone Number")
        status_ix = headers.index("Status")
        date_ix = headers.index("Date")
        rows = list(reader)

    cutoff = datetime.now() - timedelta(days=MONTHS_CUTOFF * 30)
    contact_leads = {}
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

    latest_lead_date = None
    for row in rows:
        if len(row) <= date_ix:
            continue
        dt = parse_lead_date(row[date_ix].strip() if date_ix < len(row) else "")
        if dt and (latest_lead_date is None or dt > latest_lead_date):
            latest_lead_date = dt
    cutoff_pending = (latest_lead_date - timedelta(days=DAYS_PENDING)) if latest_lead_date else datetime.min

    first_n = [r for r in rows if len(r) > max(lead_id_ix, email_ix)][:DRY_RUN_N]

    print(f"DRY RUN - First {DRY_RUN_N} leads (pending = within {DAYS_PENDING} days of latest lead in file)\n")
    print(f"{'Lead ID':<12} {'Status':<8} {'Email/Phone':<28} {'Match':<6} {'Conf':<4} {'Quot':<5} {'Quote':<10} {'Sale':<10}  Note")
    print("-" * 105)

    for row in first_n:
        lead_id = row[lead_id_ix].strip()
        email_raw = row[email_ix].strip() if email_ix < len(row) else ""
        lead_name = row[contact_name_ix].strip() if contact_name_ix < len(row) else ""
        phone = row[phone_ix].strip() if phone_ix < len(row) else ""
        canonical_email, match_method, match_conf = resolve_lead(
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

        qv_str = f"{quote_val:,.2f}" if quote_val else "0"
        sv_str = f"{sale_val:,.2f}" if sale_val else "0"
        ident = (email_raw or phone or "(none)")[:27]
        note = "gets value" if gets_value else ("no match" if not canonical_email else "Repeat/old")

        print(f"{lead_id:<12} {row[status_ix].strip() if status_ix < len(row) else '':<8} {ident:<28} {match_method:<6} {match_conf!s:<4} {quotable:<8} {qv_str:<10} {sv_str:<10}  {note}")

    print("-" * 105)
    print("\n--- LEADS THAT GET VALUE (CRM match, chosen per contact) - up to {} ---\n".format(DRY_RUN_N))
    print(f"{'Lead ID':<12} {'Match':<6} {'Conf':<4} {'Email (canonical)':<36} {'Quotable':<8} {'Quote':<12} {'Sale':<12}")
    print("-" * 95)

    shown = 0
    for row in rows:
        if len(row) <= email_ix:
            continue
        lead_id = row[lead_id_ix].strip()
        email_raw = row[email_ix].strip() if email_ix < len(row) else ""
        lead_name = row[contact_name_ix].strip() if contact_name_ix < len(row) else ""
        phone = row[phone_ix].strip() if phone_ix < len(row) else ""
        canonical_email, match_method, match_conf = resolve_lead(
            email_raw, lead_name, phone,
            email_to_canonical, name_to_canonical, phone_to_canonical,
            has_quote, sales_total,
        )
        if lead_id not in chosen_lead_ids or not canonical_email:
            continue
        quotable = "yes" if (canonical_email in has_quote or canonical_email in sales_total) else "no"
        quote_val = quote_total.get(canonical_email, 0) or sales_total.get(canonical_email, 0)
        sale_val = sales_total.get(canonical_email, 0)
        qv_str = f"{quote_val:,.2f}" if quote_val else "0"
        sv_str = f"{sale_val:,.2f}" if sale_val else "0"
        print(f"{lead_id:<12} {match_method:<6} {match_conf!s:<4} {canonical_email:<36} {quotable:<8} {qv_str:<12} {sv_str:<12}")
        shown += 1
        if shown >= DRY_RUN_N:
            break

    print("-" * 95)
    print("\nMatch: email=100%, phone=95%, name=85%. Search Lead IDs in WhatConverts and canonical email in CRM to verify.")


if __name__ == "__main__":
    main()
