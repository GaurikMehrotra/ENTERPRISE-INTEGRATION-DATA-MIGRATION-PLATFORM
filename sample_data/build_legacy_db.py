"""Builds sample_data/legacy_erp.sqlite — a DEMO legacy ERP database (read-only source).

Run: python sample_data/build_legacy_db.py
"""

import os
import sqlite3
from datetime import datetime, timedelta, timezone

PATH = os.path.join(os.path.dirname(__file__), "legacy_erp.sqlite")

COMPANIES = ["Acme Corp", "Globex", "Initech", "Umbrella Co", "Hooli", "Vandelay Industries", "Stark Supply",
             "Wayne Logistics", "Tyrell Systems", "Cyberdyne"]
CITIES = [("Chicago", "60601", "US"), ("Munich", "80331", "DE"), ("Bengaluru", "560001", "IN"),
          ("Manchester", "M1 1AE", "GB"), ("Toronto", "M5H 2N2", "CA")]


def build() -> None:
    if os.path.exists(PATH):
        os.remove(PATH)
    c = sqlite3.connect(PATH)
    c.execute("""CREATE TABLE CUST_MASTER (
        CUST_NO TEXT PRIMARY KEY, CUST_NM TEXT, CONTACT_EMAIL TEXT, TEL TEXT, CITY TEXT, POSTCODE TEXT,
        CTRY TEXT, CREDIT_BAL TEXT, ACTIVE_FLG TEXT, OPEN_DT TEXT, LAST_UPD_TS TEXT)""")
    base = datetime(2025, 6, 1, tzinfo=timezone.utc)
    rows = []
    for i in range(60):
        city, pc, ctry = CITIES[i % len(CITIES)]
        name = COMPANIES[i % len(COMPANIES)] + (f" #{i // len(COMPANIES)}" if i >= len(COMPANIES) else "")
        email = f"accounts{i}@{COMPANIES[i % len(COMPANIES)].split()[0].lower()}.example" if i % 17 else "  "
        rows.append((f"C{i:05d}", name.upper() if i % 3 == 0 else name, email, f"+1-555-{1000 + i}", city.upper(), pc,
                     ctry, f"{(i * 731.25) % 25000:.2f}", "Y" if i % 5 else "N",
                     (base - timedelta(days=400 - i * 3)).strftime("%d/%m/%Y"),
                     (base + timedelta(hours=i * 7)).isoformat()))
    c.executemany("INSERT INTO CUST_MASTER VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    c.commit()
    c.close()
    print(f"wrote {PATH} ({len(rows)} customers)")


if __name__ == "__main__":
    build()
