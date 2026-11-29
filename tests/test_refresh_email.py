"""The weekly refresh report email (scripts/refresh_email.py)."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "refresh_email", Path(__file__).resolve().parent.parent / "scripts" / "refresh_email.py")
refresh_email = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refresh_email)


def test_changed_tables_come_first_and_are_highlighted():
    report = {"run_at": "2026-11-29T06:00:00", "unmatched_players": [], "unmatched_count": 0,
              "row_counts": {"dim_games": 100, "fact_plays": 1000, "fact_injuries": 90, "ref_new": 5}}
    prev = {"row_counts": {"dim_games": 100, "fact_plays": 900, "fact_injuries": 95, "ref_old": 7}}
    audit = [{"severity": "warning", "table": "fact_plays", "check": "stale_week", "message": "<week 18>"}]
    check = "  Gold Layer Row Counts\n| dim_games | 100 |\n  Name Resolution Coverage\n| ref_combine | 0% |\n"

    c = refresh_email.count_changes(prev["row_counts"], report["row_counts"])
    assert c["changed"] == [("fact_plays", 900, 1000), ("fact_injuries", 95, 90)]  # biggest first
    assert (c["new"], c["removed"], c["unchanged"]) == ([("ref_new", 5)], [("ref_old", 7)], [("dim_games", 100)])

    subject, body, text = refresh_email.build_email(report, prev, audit, "", check, "https://example.com/run")
    assert subject == "NFL Refresh complete — 2026-11-29: 4 tables changed, 1 audit warning"
    assert "+100 (+11.1%)" in body and "-5 (-5.3%)" in body and "(new)" in body and "(removed)" in body
    assert body.index("fact_plays") < body.index("Unchanged (1)") < body.index("dim_games 100")
    assert "&lt;week 18&gt;" in body  # escaped
    assert "Gold Layer Row Counts" not in body and "Name Resolution Coverage" in body
    assert body.index("fuzzy_review = weaker match") < body.index("<pre")  # legend above the tables
    assert "fuzzy_review = weaker match" in text
    assert "* fact_plays" in text and "900 ->" in text

    subject, *_ = refresh_email.build_email(report, {"row_counts": report["row_counts"]}, [], "", "")
    assert subject == "NFL Refresh complete — 2026-11-29: no row count changes"
