"""Build a single-file HTML dashboard from the SQLite database (standard library only)."""

from __future__ import annotations

import html
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "build" / "insurance_property_cat_risk_medium.sqlite"
SQL = ROOT / "sql" / "queries.sql"


def queries() -> dict[int, str]:
    """Reuse sql/queries.sql so the dashboard and the analysis share one definition."""
    parts = re.split(r"^-- Query (\d+)\..*$", SQL.read_text(), flags=re.M)
    return {int(n): sql.strip() for n, sql in zip(parts[1::2], parts[2::2])}


def rows(conn: sqlite3.Connection, sql: str) -> list[dict]:
    cur = conn.execute(sql)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def bars(data: list[dict], label: str, series: list[tuple[str, str]], unit: str) -> str:
    """Grouped horizontal bar chart. series = [(column, legend)]."""
    top = max(r[k] for r in data for k, _ in series)
    out = ['<div class="legend">']
    out += [f'<span><i class="c{i}"></i>{html.escape(n)}</span>' for i, (_, n) in enumerate(series)]
    out.append("</div>")
    for r in data:
        out.append(f'<div class="group"><div class="name">{html.escape(str(r[label]))}</div><div>')
        for i, (key, name) in enumerate(series):
            width = 82 * r[key] / top
            out.append(f'<div class="row" title="{html.escape(name)}: {r[key]}{unit}"><i class="c{i}" style="width:{width:.1f}%"></i><b>{r[key]}{unit}</b></div>')
        out.append("</div></div>")
    return "".join(out)


def table(data: list[dict]) -> str:
    head = "".join(f"<th>{html.escape(k)}</th>" for k in data[0])
    body = "".join("<tr>" + "".join(f"<td>{html.escape(str(v))}</td>" for v in r.values()) + "</tr>" for r in data)
    return f'<div class="scroll"><table><tr>{head}</tr>{body}</table></div>'


def main() -> None:
    q = queries()
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    ep = rows(conn, q[7])
    for r in ep:
        r["rp"] = f"1-in-{r['return_period']}"
    tail = rows(conn, q[8])
    aal = rows(conn, q[5])
    versions = [("oep_as_received", "As received"), ("oep_cleansed", "Cleansed")]
    cards = [
        ("Occurrence EP curve, gross (US$M)", bars(ep, "rp", versions, "")),
        ("AAL by peril (US$M)", bars(aal, "peril_code", [("aal_as_received_musd", "As received"), ("aal_cleansed_musd", "Cleansed")], "")),
        ("Share of AAL vs share of 1-in-250 tail", bars(tail, "peril_code", [("aal_share_pct", "AAL share"), ("tail_share_pct", "Tail share")], "%")),
        ("Cat XoL tower", table(rows(conn, q[10]))),
        ("Zone accumulation, top 8", table(rows(conn, q[12]))),
        ("Exposure data quality by source", table(rows(conn, q[1]))),
    ]
    sections = "".join(f"<section><h2>{t}</h2>{body}</section>" for t, body in cards)
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Harborline CAT Portfolio Review</title>
<style>
:root{{--bg:#f9f9f7;--card:#fcfcfb;--ink:#0b0b0b;--muted:#52514e;--line:#e4e3df;--c0:#2a78d6;--c1:#1baf7a}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0d0d0d;--card:#1a1a19;--ink:#fff;--muted:#c3c2b7;--line:#33332f;--c0:#3987e5;--c1:#199e70}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:14px/1.4 system-ui,sans-serif;padding:24px;max-width:960px;margin-inline:auto}}
h1{{font-size:22px;margin:0 0 4px}}h2{{font-size:15px;margin:0 0 12px}}p{{color:var(--muted);margin:0 0 16px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px;margin-bottom:16px}}
.legend{{display:flex;gap:16px;color:var(--muted);margin-bottom:8px}}
.legend i{{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}}
.group{{display:grid;grid-template-columns:90px 1fr;margin-bottom:10px}}.name{{color:var(--muted)}}
.row{{display:flex;align-items:center;gap:8px;margin-bottom:2px}}.row i{{height:12px;border-radius:0 4px 4px 0}}.row b{{font-weight:400}}
.c0{{background:var(--c0)}}.c1{{background:var(--c1)}}
.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}
th,td{{border-bottom:1px solid var(--line);padding:5px 8px;text-align:right;white-space:nowrap}}th{{color:var(--muted);font-weight:500}}
th:first-child,td:first-child{{text-align:left}}
</style></head><body>
<h1>Harborline CAT Portfolio Review</h1>
<p>In-force 12/01/2026. Synthetic data with a simplified teaching model; not Moody's RMS output.</p>
{sections}
</body></html>"""
    (ROOT / "outputs" / "dashboard.html").write_text(page)
    print("wrote outputs/dashboard.html")


if __name__ == "__main__":
    main()
