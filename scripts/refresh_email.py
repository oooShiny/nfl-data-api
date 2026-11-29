"""Build and send the report email at the end of the weekly refresh
(.github/workflows/refresh.yml).

The email is HTML with a plain-text fallback. Tables whose row counts
changed since the last run come first and are highlighted; unchanged tables
follow in a compact list.

    uv run python scripts/refresh_email.py --report report.json --previous prev_counts.json \\
        --audit-json audit.json --audit-text audit.txt --check-text check.txt [--dry-run out.html]

Sends through Resend (RESEND_API_KEY, RESEND_DOMAIN, REPORT_TO). With
--dry-run it writes the HTML to a file instead of sending.
"""
import argparse
import html
import json
import os
from pathlib import Path

ADDED, REMOVED, CHANGED_BG, NEW_BG = "#1a7f37", "#cf222e", "#fff8c5", "#ddf4ff"
CELL = "padding:4px 10px;border-bottom:1px solid #d0d7de;"
NUM = CELL + "text-align:right;font-variant-numeric:tabular-nums;"
PRE = ("font-family:Menlo,Consolas,monospace;font-size:11px;line-height:1.3;background:#f6f8fa;"
       "padding:10px;border-radius:6px;overflow-x:auto;white-space:pre;")


# A reminder of what the nfl check tables mean, shown above them in the email.
CHECK_LEGEND = [
    ("Name Resolution Coverage",
     "Reference tables that come with player names only (combine, contracts, draft picks, trades): "
     "Resolved = rows matched to a player ID (gsis_id). The unmatched ones are mostly players who "
     "never played an NFL game (undrafted combine invites, picks who never made a roster)."),
    ("name_resolution (method)",
     "The name-matching lookup table, by how each name was matched: id_anchor = play-by-play name "
     "that already had an ID (just gets the full name); fuzzy = name-only match at 0.88+ similarity, "
     "used automatically; fuzzy_review = weaker match (0.72-0.88), NOT used until reviewed with "
     "nfl review / nfl ai-review; manual / llm_accepted = reviewed and used (an AI match only when "
     "the years fit); rejected / llm_rejected = reviewed, no match; year_rejected = the source's year "
     "doesn't fit the suggested player's career."),
    ("Key Column Null Rates",
     "Sanity check that key ID and name columns are filled in; anything above ~0% is worth a look."),
]


def count_changes(prev: dict, curr: dict) -> dict:
    """Split tables into changed (with previous and current counts), new,
    removed and unchanged."""
    changed, new, unchanged = [], [], []
    for table, n in curr.items():
        p = prev.get(table)
        if p is None:
            new.append((table, n))
        elif n != p:
            changed.append((table, p, n))
        else:
            unchanged.append((table, n))
    removed = [(t, p) for t, p in prev.items() if t not in curr]
    # Biggest change first.
    changed.sort(key=lambda r: abs((r[2] or 0) - (r[1] or 0)), reverse=True)
    return {"changed": changed, "new": new, "removed": removed, "unchanged": unchanged}


def _fmt(n) -> str:
    return "—" if n is None else f"{n:,}"


def _delta(p, n) -> tuple[str, str]:
    """('+1,234 (+0.5%)', colour)."""
    if p is None or n is None:
        return "", "#57606a"
    d = n - p
    pct = f" ({d / p:+.1%})" if p else ""
    return f"{d:+,}{pct}", ADDED if d > 0 else REMOVED


def _th(text, align="left"):
    return (f'<th style="{CELL}text-align:{align};background:#f6f8fa;font-weight:600;">'
            f"{html.escape(text)}</th>")


def build_email(report: dict, prev: dict, audit: list, audit_text: str, check_text: str,
                run_url: str | None = None) -> tuple[str, str, str]:
    """(subject, html, text) for the success email."""
    date = report["run_at"][:10]
    # nfl check starts with the row counts, which the change table already
    # covers; keep what follows (name resolution coverage).
    cut = check_text.find("Name Resolution Coverage")
    if cut > 0:
        check_text = check_text[check_text.rfind("\n", 0, cut) + 1:]
    c = count_changes(prev.get("row_counts", {}), report["row_counts"])
    warnings = [f for f in audit if f.get("severity") == "warning"]
    errors = [f for f in audit if f.get("severity") == "error"]
    n_changed = len(c["changed"]) + len(c["new"]) + len(c["removed"])

    subject = f"NFL Refresh complete — {date}: " + (
        f"{n_changed} table{'s' if n_changed != 1 else ''} changed" if n_changed else "no row count changes")
    if warnings:
        subject += f", {len(warnings)} audit warning{'s' if len(warnings) != 1 else ''}"

    # ── HTML ────────────────────────────────────────────────────────────────
    h = [f'<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;font-size:14px;'
         f'color:#1f2328;max-width:760px;">',
         f'<h2 style="margin:0 0 4px;">NFL data refresh complete — {date}</h2>']
    summary = (f"<b>{n_changed}</b> of {len(report['row_counts'])} tables changed row counts"
               if n_changed else f"No row count changes in {len(report['row_counts'])} tables")
    summary += f" · <b>{len(warnings)}</b> audit warning{'s' if len(warnings) != 1 else ''}"
    if errors:
        summary += f' · <b style="color:{REMOVED}">{len(errors)} errors</b>'
    if run_url:
        summary += f' · <a href="{html.escape(run_url)}">workflow run</a>'
    h.append(f'<p style="margin:0 0 16px;color:#57606a;">{summary}</p>')

    h.append('<h3 style="margin:16px 0 6px;">Row count changes</h3>')
    if n_changed:
        h.append('<table style="border-collapse:collapse;font-size:13px;">'
                 f'<tr>{_th("Table")}{_th("Previous", "right")}{_th("Now", "right")}{_th("Change", "right")}</tr>')
        for table, p, n in c["changed"]:
            d, colour = _delta(p, n)
            h.append(f'<tr style="background:{CHANGED_BG};"><td style="{CELL}"><b>{html.escape(table)}</b></td>'
                     f'<td style="{NUM}">{_fmt(p)}</td><td style="{NUM}">{_fmt(n)}</td>'
                     f'<td style="{NUM}color:{colour};font-weight:600;">{d}</td></tr>')
        for table, n in c["new"]:
            h.append(f'<tr style="background:{NEW_BG};"><td style="{CELL}"><b>{html.escape(table)}</b> '
                     f'<span style="color:#0969da;">(new)</span></td><td style="{NUM}">—</td>'
                     f'<td style="{NUM}">{_fmt(n)}</td><td style="{NUM}"></td></tr>')
        for table, p in c["removed"]:
            h.append(f'<tr><td style="{CELL}"><b>{html.escape(table)}</b> <span style="color:{REMOVED};">'
                     f'(removed)</span></td><td style="{NUM}">{_fmt(p)}</td><td style="{NUM}">—</td>'
                     f'<td style="{NUM}"></td></tr>')
        h.append("</table>")
    else:
        h.append('<p style="margin:0;">None.</p>')

    if c["unchanged"]:
        h.append(f'<h3 style="margin:20px 0 6px;">Unchanged ({len(c["unchanged"])})</h3>'
                 '<p style="margin:0;font-size:12px;color:#57606a;line-height:1.7;">'
                 + " · ".join(f"{html.escape(t)} {_fmt(n)}" for t, n in sorted(c["unchanged"])) + "</p>")

    h.append(f'<h3 style="margin:20px 0 6px;">Data audit ({len(errors)} errors, {len(warnings)} warnings)</h3>')
    if audit:
        h.append('<table style="border-collapse:collapse;font-size:13px;">'
                 f'<tr>{_th("")}{_th("Table")}{_th("Check")}{_th("Details")}</tr>')
        for f in sorted(audit, key=lambda f: (f.get("severity") != "error", f.get("table", ""))):
            colour = REMOVED if f.get("severity") == "error" else "#9a6700"
            h.append(f'<tr><td style="{CELL}color:{colour};font-weight:600;">{html.escape(f.get("severity", ""))}</td>'
                     f'<td style="{CELL}">{html.escape(f.get("table", ""))}</td>'
                     f'<td style="{CELL}">{html.escape(f.get("check", ""))}</td>'
                     f'<td style="{CELL}">{html.escape(f.get("message", ""))}</td></tr>')
        h.append("</table>")
    elif audit_text:
        h.append(f'<pre style="{PRE}">{html.escape(audit_text[:4000])}</pre>')
    else:
        h.append('<p style="margin:0;">No findings.</p>')

    unmatched = report.get("unmatched_players", [])
    h.append(f'<h3 style="margin:20px 0 6px;">Unmatched players ({report.get("unmatched_count", len(unmatched)):,})</h3>')
    if unmatched:
        by_source: dict[str, int] = {}
        for u in unmatched:
            key = f'{u["source"]} ({u["method"]})'
            by_source[key] = by_source.get(key, 0) + 1
        h.append('<p style="margin:0 0 4px;font-size:13px;">'
                 + " · ".join(f"{html.escape(k)}: {v:,}" for k, v in sorted(by_source.items(), key=lambda kv: -kv[1]))
                 + "</p>")
        h.append('<p style="margin:0;font-size:12px;color:#57606a;">'
                 + ", ".join(html.escape(u["raw_name"]) for u in unmatched[:50])
                 + (f" … and {len(unmatched) - 50:,} more" if len(unmatched) > 50 else "") + "</p>")
    else:
        h.append('<p style="margin:0;">None.</p>')

    if check_text:
        h.append('<h3 style="margin:20px 0 6px;">Name resolution (nfl check)</h3>'
                 '<table style="border-collapse:collapse;font-size:12px;color:#57606a;margin:0 0 8px;">'
                 + "".join(f'<tr><td style="padding:2px 10px 2px 0;vertical-align:top;white-space:nowrap;">'
                           f'<b>{html.escape(k)}</b></td><td style="padding:2px 0;">{html.escape(v)}</td></tr>'
                           for k, v in CHECK_LEGEND)
                 + f'</table><pre style="{PRE}">{html.escape(check_text[:6000])}</pre>')
    h.append("</div>")

    # ── Plain text fallback ─────────────────────────────────────────────────
    w = max([len(t) for t in report["row_counts"]] + [len(t) for t, _ in c["removed"]] + [5])
    t = [f"NFL Data Refresh Complete — {date}", ""]
    if run_url:
        t += [run_url, ""]
    t.append(f"ROW COUNT CHANGES ({n_changed})")
    for table, p, n in c["changed"]:
        t.append(f"  * {table.ljust(w)} {_fmt(p).rjust(11)} -> {_fmt(n).rjust(11)}  {_delta(p, n)[0]}")
    for table, n in c["new"]:
        t.append(f"  * {table.ljust(w)} {'(new)'.rjust(11)} -> {_fmt(n).rjust(11)}")
    for table, p in c["removed"]:
        t.append(f"  * {table.ljust(w)} {_fmt(p).rjust(11)} -> {'(removed)'.rjust(11)}")
    if not n_changed:
        t.append("  None")
    t += ["", f"UNCHANGED ({len(c['unchanged'])})"]
    t += [f"    {table.ljust(w)} {_fmt(n).rjust(11)}" for table, n in sorted(c["unchanged"])]
    t += ["", f"DATA AUDIT ({len(errors)} errors, {len(warnings)} warnings)"]
    t += [f"  {f.get('severity', '')}: {f.get('table', '')} {f.get('check', '')}: {f.get('message', '')}" for f in audit]
    t += ["", f"UNMATCHED PLAYERS ({report.get('unmatched_count', len(unmatched)):,})"]
    t += [f"  - {u['raw_name']} ({u['source']}, {u['method']})" for u in unmatched[:50]] or ["  None"]
    if len(unmatched) > 50:
        t.append(f"  ... and {len(unmatched) - 50:,} more")
    t += ["", "NFL CHECK OUTPUT"] + [f"  {k}: {v}" for k, v in CHECK_LEGEND] + ["", check_text[:3000]]
    return subject, "\n".join(h), "\n".join(t)


def _read(path: str | None, default: str = "") -> str:
    return Path(path).read_text() if path and Path(path).exists() else default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", required=True)
    ap.add_argument("--previous", required=True)
    ap.add_argument("--audit-json")
    ap.add_argument("--audit-text")
    ap.add_argument("--check-text")
    ap.add_argument("--run-url")
    ap.add_argument("--dry-run", metavar="HTML_FILE", help="write the HTML here instead of sending")
    args = ap.parse_args()

    subject, body_html, body_text = build_email(
        json.loads(_read(args.report)), json.loads(_read(args.previous, "{}")),
        json.loads(_read(args.audit_json, "[]")), _read(args.audit_text), _read(args.check_text),
        args.run_url)
    if args.dry_run:
        Path(args.dry_run).write_text(body_html)
        print(subject)
        print(body_text)
        return

    import resend
    resend.api_key = os.environ["RESEND_API_KEY"]
    resend.Emails.send({
        "from": "nfl-pipeline@" + os.environ["RESEND_DOMAIN"],
        "to": [os.environ["REPORT_TO"]],
        "subject": subject,
        "html": body_html,
        "text": body_text,
    })
    print("Report email sent:", subject)


if __name__ == "__main__":
    main()
