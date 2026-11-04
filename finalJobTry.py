#!/usr/bin/env python3
"""
Weekly sync: Consider job board (consider.com/jobs/search/all?order=time)
          -> Airtable base appbfApI15Q3kM6qe / table tblrmwp6VcRkAHvUD

Fetches the 50 newest jobs from the last 7 days and upserts them into Airtable,
using "Job URL" as the unique key (re-runs never create duplicates).

On start it reads your table's schema and creates any missing fields, and it
adapts to the field types you already have (e.g. multi-select vs. text).
"""

import os
import sys
import time
import requests
from dotenv import load_dotenv

load_dotenv()

# --- Config & Credential Sanitization ---------------------------------------
BASE_ID = os.environ.get("AIRTABLE_BASE_ID", "appbfApI15Q3kM6qe").strip().strip("'\"")
TABLE_ID = os.environ.get("AIRTABLE_TABLE_ID", "tblrmwp6VcRkAHvUD").strip().strip("'\"")

raw_consider_key = os.environ.get("CONSIDER_API_KEY", "")
raw_airtable_token = os.environ.get("AIRTABLE_PAT") or os.environ.get("AIRTABLE_PERSONAL_ACCESS_TOKEN", "")

if not raw_consider_key:
    sys.exit("Error: CONSIDER_API_KEY environment variable is not set.")
if not raw_airtable_token:
    sys.exit("Error: AIRTABLE_PAT / AIRTABLE_PERSONAL_ACCESS_TOKEN environment variable is not set.")

CONSIDER_API_KEY = raw_consider_key.strip().strip("'\"")
AIRTABLE_TOKEN = raw_airtable_token.strip().strip("'\"")

JOBS_WANTED = 50     # API max per request is 50
LOOKBACK = "P7D"     # ISO 8601 duration: last 7 days
MERGE_FIELD = "Job URL"

CONSIDER_URL = "https://boards.considerapi.com/v0/jobs"
AT_HEADERS = {
    "Authorization": f"Bearer {AIRTABLE_TOKEN}",
    "Content-Type": "application/json"
}
AT_RECORDS = f"https://api.airtable.com/v0/{BASE_ID}/{TABLE_ID}"
AT_META = f"https://api.airtable.com/v0/meta/bases/{BASE_ID}/tables"

# Fields this script writes: name -> schema definition if missing.
FIELDS = {
    "Title": {"type": "singleLineText"},
    "Company": {"type": "singleLineText"},
    "Company Domain": {"type": "singleLineText"},
    "Job URL": {"type": "singleLineText"},
    "Created At": {"type": "dateTime", "options": {
        "dateFormat": {"name": "iso"}, "timeFormat": {"name": "24hour"}, "timeZone": "utc"}},
    "Locations": {"type": "multilineText"},
    "Remote": {"type": "checkbox", "options": {"icon": "check", "color": "greenBright"}},
    "Featured": {"type": "checkbox", "options": {"icon": "check", "color": "yellowBright"}},
    "Functions": {"type": "singleLineText"},
    "Seniorities": {"type": "singleLineText"},
    "Skills": {"type": "multilineText"},
    "Salary Min": {"type": "number", "options": {"precision": 0}},
    "Salary Max": {"type": "number", "options": {"precision": 0}},
    "Salary Currency": {"type": "singleLineText"},
    "Salary Period": {"type": "singleLineText"},
    "Years Exp Min": {"type": "number", "options": {"precision": 0}},
    "Years Exp Max": {"type": "number", "options": {"precision": 0}},
    "Company Logo": {"type": "singleLineText"},
    "Description": {"type": "multilineText"},
}


# --- Consider API -----------------------------------------------------------
def fetch_jobs():
    jobs, url = [], CONSIDER_URL
    params = {
        "limit": min(JOBS_WANTED, 50),
        "createdSince": LOOKBACK,
        "orderBy": "createdAt",
        "description": "true",
    }
    headers = {"X-API-Key": CONSIDER_API_KEY}
    while url and len(jobs) < JOBS_WANTED:
        r = requests.get(url, headers=headers, params=params, timeout=30)
        r.raise_for_status()
        body = r.json()
        jobs.extend(body.get("data", []))
        url = body.get("links", {}).get("next") if body.get("hasNext") else None
        params = None  # "next" link already carries query params
    return jobs[:JOBS_WANTED]


# --- Airtable schema --------------------------------------------------------
def get_schema():
    """Return {field_name: field_type} for the table, creating missing fields."""
    r = requests.get(AT_META, headers=AT_HEADERS, timeout=30)
    if r.status_code in (401, 403):
        print("Can't read schema (token needs schema.bases:read). "
              "Continuing without auto-setup; fields must already exist.", file=sys.stderr)
        return None
    r.raise_for_status()
    table = next((t for t in r.json().get("tables", []) if t["id"] == TABLE_ID), None)
    if table is None:
        sys.exit(f"Table {TABLE_ID} not found in base {BASE_ID}. Check token access.")

    schema = {f["name"]: f["type"] for f in table["fields"]}

    for name, spec in FIELDS.items():
        if name in schema:
            continue
        body = {"name": name, **spec}
        cr = requests.post(f"{AT_META}/{TABLE_ID}/fields", headers=AT_HEADERS, json=body, timeout=30)
        if cr.ok:
            schema[name] = spec["type"]
            print(f"Created missing field: {name}")
            time.sleep(0.25)
        else:
            print(f"Could not create field '{name}': {cr.text}", file=sys.stderr)
    return schema


def fmt_list(values, field_type):
    """Multi-select fields want a list; everything else gets a joined string."""
    values = values or []
    return values if field_type == "multipleSelects" else ", ".join(values)


def to_fields(job, schema):
    salary = job.get("salary") or {}
    years = job.get("yearsExperience") or {}
    logos = job.get("companyLogos") or []

    # Safely extract logo URL to avoid subscript errors on malformed/empty data
    logo_url = None
    if isinstance(logos, list) and len(logos) > 0 and isinstance(logos[0], dict):
        logo_url = logos[0].get("src")

    t = (lambda n: (schema or {}).get(n))

    fields = {
        "Title": job.get("title"),
        "Company": job.get("companyName"),
        "Company Domain": job.get("companyDomain"),
        "Job URL": job.get("url"),
        "Created At": job.get("createdAt"),
        "Locations": fmt_list(job.get("locations"), t("Locations")),
        "Remote": bool(job.get("remote")),
        "Featured": bool(job.get("isFeatured")),
        "Functions": fmt_list(job.get("functions"), t("Functions")),
        "Seniorities": fmt_list(job.get("seniorities"), t("Seniorities")),
        "Skills": fmt_list(job.get("skills"), t("Skills")),
        "Salary Min": salary.get("minValue"),
        "Salary Max": salary.get("maxValue"),
        "Salary Currency": salary.get("currency"),
        "Salary Period": salary.get("period"),
        "Years Exp Min": years.get("min"),
        "Years Exp Max": years.get("max"),
        "Company Logo": logo_url,
        "Description": job.get("description"),
    }

    # Prune empty and null fields
    fields = {k: v for k, v in fields.items() if v not in (None, "", [])}

    # Only include fields present in table when schema is available
    if schema:
        fields = {k: v for k, v in fields.items() if k in schema}

    return fields


# --- Upload -----------------------------------------------------------------
def upsert(jobs, schema):
    records = [{"fields": to_fields(j, schema)} for j in jobs if j.get("url")]
    for i in range(0, len(records), 10):  # Airtable batch limit: 10 per request
        payload = {
            "performUpsert": {"fieldsToMergeOn": [MERGE_FIELD]},
            "typecast": True,
            "records": records[i:i + 10],
        }
        r = requests.patch(AT_RECORDS, headers=AT_HEADERS, json=payload, timeout=30)
        if not r.ok:
            print(f"Airtable error {r.status_code}: {r.text}", file=sys.stderr)
            r.raise_for_status()
        time.sleep(0.25)  # Stay within 5 req/sec rate limit
    return len(records)


def main():
    dry = "--dry-run" in sys.argv
    jobs = fetch_jobs()
    print(f"Fetched {len(jobs)} jobs from Consider")
    if not jobs:
        return
    if dry:
        for j in jobs[:5]:
            print(f"  {j.get('createdAt')}  {j.get('companyName')}: {j.get('title')}")
        print("Dry run: nothing uploaded.")
        return
    schema = get_schema()
    print(f"Upserted {upsert(jobs, schema)} jobs into Airtable")


if __name__ == "__main__":
    main()