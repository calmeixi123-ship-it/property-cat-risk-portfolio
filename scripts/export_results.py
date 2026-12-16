"""Run every query in sql/queries.sql and save each result to outputs/queries/."""

from __future__ import annotations

import csv
import sqlite3

from build_dashboard import DB, ROOT, queries


def main() -> None:
    out = ROOT / "outputs" / "queries"
    out.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    for number, sql in queries().items():
        cursor = conn.execute(sql)
        with open(out / f"query_{number:02d}.csv", "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([c[0] for c in cursor.description])
            writer.writerows(cursor)
    print(f"wrote {len(queries())} files to outputs/queries/")


if __name__ == "__main__":
    main()
