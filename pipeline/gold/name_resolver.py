"""Build the name_resolution lookup table in DuckDB.

Two resolution strategies:
  id_anchor  — play has a gsis_id already; pull canonical name from dim_players
  fuzzy      — no gsis_id; match raw name against dim_players via rapidfuzz

The resulting table maps (raw_name, source) → (resolved_gsis_id, canonical_name,
confidence, method) and is used by views and downstream queries.

Review decisions (nfl accept / nfl reject / nfl ai-review) are saved to
data/name_resolution_reviews.csv, which is committed, and re-applied every time
the table is built, so they survive rebuilds and reach the weekly refresh.
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import duckdb
from rapidfuzz import process, fuzz
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, MofNCompleteColumn

from pipeline.silver.name_normalizer import (
    normalize_for_comparison,
    last_name_key,
    first_initial,
)

console = Console()

REVIEWS_FILE = Path(__file__).resolve().parents[2] / "data" / "name_resolution_reviews.csv"
REVIEW_FIELDS = ["raw_name", "source", "method", "gsis_id", "reviewed_on"]
REVIEWED_METHODS = ("manual", "llm_accepted", "rejected", "llm_rejected", "year_rejected")

# Confidence thresholds
AUTO_ACCEPT  = 0.88   # auto-match, no review needed
REVIEW_FLOOR = 0.72   # flag for manual review; below this = no match


def _build_player_index(con: duckdb.DuckDBPyConnection) -> dict:
    """Build a lookup structure from dim_players for fast candidate generation.

    Returns:
        {
          last_name_key: [(gsis_id, display_name, comparison_key), ...]
        }
    """
    rows = con.execute(
        "SELECT gsis_id, display_name FROM dim_players WHERE display_name IS NOT NULL"
    ).fetchall()

    index: dict[str, list[tuple]] = {}
    for gsis_id, display_name in rows:
        lk = last_name_key(display_name)
        entry = (gsis_id, display_name, normalize_for_comparison(display_name))
        index.setdefault(lk, []).append(entry)

    return index


def _fuzzy_match(
    raw_name: str,
    player_index: dict,
) -> tuple[str | None, str | None, float]:
    """Try to match raw_name to a gsis_id.

    Returns (gsis_id, canonical_name, confidence) or (None, None, 0.0).
    """
    lk = last_name_key(raw_name)
    fi = first_initial(raw_name)
    comp_key = normalize_for_comparison(raw_name)

    if not lk or not comp_key:
        return None, None, 0.0

    # Candidate pool: same last-name bucket, optionally same first initial
    candidates = player_index.get(lk, [])
    if not candidates:
        # Fallback: try without first-initial constraint
        return None, None, 0.0

    # Score each candidate using token_sort_ratio (handles word-order differences)
    best_score = 0.0
    best_entry = None
    for gsis_id, display_name, ckey in candidates:
        # Require matching first initial when we have one
        if fi and ckey and ckey[0] != fi:
            continue
        score = fuzz.token_sort_ratio(comp_key, ckey) / 100.0
        if score > best_score:
            best_score = score
            best_entry = (gsis_id, display_name)

    if best_entry and best_score >= REVIEW_FLOOR:
        return best_entry[0], best_entry[1], best_score

    return None, None, 0.0


def _collect_id_anchored(con: duckdb.DuckDBPyConnection) -> list[tuple]:
    """Collect all (raw_name, source, gsis_id) pairs where the play already has an ID."""
    sources = [
        ("fact_pass_plays",  "passer_player_name",   "passer_player_id"),
        ("fact_pass_plays",  "receiver_player_name",  "receiver_player_id"),
        ("fact_rush_plays",  "rusher_player_name",    "rusher_player_id"),
        ("fact_kick_plays",  "kicker_player_name",    "kicker_player_id"),
        ("fact_kick_plays",  "return_player_name",    "return_player_id"),
    ]
    rows = []
    for table, name_col, id_col in sources:
        result = con.execute(f"""
            SELECT DISTINCT {name_col} AS raw_name,
                            '{table}.{name_col}' AS source,
                            {id_col} AS gsis_id
            FROM {table}
            WHERE {name_col} IS NOT NULL AND {id_col} IS NOT NULL
        """).fetchall()
        rows.extend(result)
    return rows


def _collect_name_only(con: duckdb.DuckDBPyConnection) -> list[tuple]:
    """Collect (raw_name, source) pairs that have no gsis_id — need fuzzy matching."""
    queries = [
        # ref tables with no or partial IDs
        ("SELECT DISTINCT player_name, 'ref_combine' FROM ref_combine WHERE player_name IS NOT NULL AND player_id IS NULL"),
        ("SELECT DISTINCT player_name, 'ref_contracts' FROM ref_contracts WHERE player_name IS NOT NULL AND player_id IS NULL"),
        ("SELECT DISTINCT player_name, 'ref_draft_picks' FROM ref_draft_picks WHERE player_name IS NOT NULL AND gsis_id IS NULL"),
        ("SELECT DISTINCT pfr_name, 'ref_trades' FROM ref_trades WHERE pfr_name IS NOT NULL"),
        # play table names where ID is null (rare but exists)
        ("SELECT DISTINCT passer_player_name, 'fact_pass_plays.passer_player_name' FROM fact_pass_plays WHERE passer_player_name IS NOT NULL AND passer_player_id IS NULL"),
        ("SELECT DISTINCT receiver_player_name, 'fact_pass_plays.receiver_player_name' FROM fact_pass_plays WHERE receiver_player_name IS NOT NULL AND receiver_player_id IS NULL"),
        ("SELECT DISTINCT rusher_player_name, 'fact_rush_plays.rusher_player_name' FROM fact_rush_plays WHERE rusher_player_name IS NOT NULL AND rusher_player_id IS NULL"),
    ]
    rows = []
    for q in queries:
        rows.extend(con.execute(q).fetchall())
    return rows


def build_name_resolution(con: duckdb.DuckDBPyConnection, rebuild: bool = False) -> None:
    """Populate the name_resolution table."""

    existing = con.execute("SELECT COUNT(*) FROM name_resolution").fetchone()[0]
    if existing > 0 and not rebuild:
        console.print(f"  [dim]name_resolution: {existing:,} rows already present, skipping (use --rebuild to force)[/dim]")
        apply_saved_reviews(con)
        return

    if rebuild:
        con.execute("DELETE FROM name_resolution")

    console.print("  Building player index from dim_players...")
    player_index = _build_player_index(con)
    total_players = sum(len(v) for v in player_index.values())
    console.print(f"  Player index: {total_players:,} players across {len(player_index):,} last-name buckets")

    # ── Pass 1: ID-anchored rows (fast, exact) ───────────────────────────────
    console.print("  Pass 1: resolving ID-anchored names...")
    id_rows = _collect_id_anchored(con)

    # Look up canonical names from dim_players
    gsis_to_name = dict(
        con.execute("SELECT gsis_id, display_name FROM dim_players WHERE display_name IS NOT NULL").fetchall()
    )

    anchored_records = []
    for raw_name, source, gsis_id in id_rows:
        canonical = gsis_to_name.get(gsis_id, raw_name)
        anchored_records.append((raw_name, source, gsis_id, canonical, 1.0, 'id_anchor'))

    if anchored_records:
        con.executemany(
            "INSERT OR REPLACE INTO name_resolution VALUES (?, ?, ?, ?, ?, ?)",
            anchored_records,
        )
    console.print(f"  [green]✓[/green] ID-anchored: {len(anchored_records):,} name→canonical mappings")

    # ── Pass 2: Fuzzy matching for name-only records ─────────────────────────
    console.print("  Pass 2: fuzzy matching name-only records...")
    name_only_rows = _collect_name_only(con)
    console.print(f"  Found {len(name_only_rows):,} name-only records to match")

    fuzzy_records = []
    no_match = []
    review_needed = []

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        console=console,
        transient=True,
    ) as progress:
        task = progress.add_task("Fuzzy matching...", total=len(name_only_rows))
        for raw_name, source in name_only_rows:
            gsis_id, canonical, confidence = _fuzzy_match(raw_name, player_index)
            progress.advance(task)

            if confidence >= AUTO_ACCEPT:
                fuzzy_records.append((raw_name, source, gsis_id, canonical, confidence, 'fuzzy'))
            elif confidence >= REVIEW_FLOOR:
                review_needed.append((raw_name, source, gsis_id, canonical, confidence, 'fuzzy_review'))
            else:
                no_match.append((raw_name, source))

    if fuzzy_records:
        con.executemany(
            "INSERT OR REPLACE INTO name_resolution VALUES (?, ?, ?, ?, ?, ?)",
            fuzzy_records,
        )
    if review_needed:
        con.executemany(
            "INSERT OR REPLACE INTO name_resolution VALUES (?, ?, ?, ?, ?, ?)",
            review_needed,
        )

    auto_n   = len(fuzzy_records)
    review_n = len(review_needed)
    miss_n   = len(no_match)

    console.print(f"  [green]✓[/green] Fuzzy: {auto_n:,} auto-matched  |  {review_n:,} need review  |  {miss_n:,} no match")

    apply_saved_reviews(con)
    total = con.execute("SELECT COUNT(*) FROM name_resolution").fetchone()[0]
    console.print(f"  [bold green]✓[/bold green] name_resolution: {total:,} total rows")


# ── Saved review decisions ───────────────────────────────────────────────────

def load_reviews(path: Path | None = None) -> dict[tuple[str, str], dict]:
    """Saved decisions keyed by (raw_name, source)."""
    path = path or REVIEWS_FILE
    if not path.exists():
        return {}
    with path.open(newline="") as f:
        return {(r["raw_name"], r["source"]): r for r in csv.DictReader(f)}


def save_reviews(decisions: list[tuple[str, str, str, str | None]], path: Path | None = None) -> None:
    """Add or replace saved decisions: (raw_name, source, method, gsis_id).
    method is one of REVIEWED_METHODS; gsis_id is None for rejections."""
    path = path or REVIEWS_FILE
    reviews = load_reviews(path)
    today = date.today().isoformat()
    for raw_name, source, method, gsis_id in decisions:
        if method not in REVIEWED_METHODS:
            raise ValueError(f"not a review decision: {method!r}")
        reviews[(raw_name, source)] = {"raw_name": raw_name, "source": source, "method": method,
                                       "gsis_id": gsis_id or "", "reviewed_on": today}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=REVIEW_FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(sorted(reviews.values(), key=lambda r: (r["source"], r["raw_name"])))


def apply_saved_reviews(con: duckdb.DuckDBPyConnection, path: Path | None = None) -> None:
    """Overwrite name_resolution rows with the saved review decisions. A decision
    whose name is no longer in the data, or whose accepted gsis_id isn't in
    dim_players, is skipped.

    nflverse lists a rookie under a temporary id (his esb_id, e.g. ROL284567)
    until he gets a real gsis_id. An accept saved with the temporary id is
    moved to the real one through dim_players.esb_id; `nfl save-reviews`
    then writes the new id to the file.

    A rejection says the suggested player wasn't him, not that nobody is: it
    is applied only while the build still has no confident match for the
    name. When nflverse later adds the right player and the build matches him
    confidently (id_anchor, or fuzzy above the review band) with years that
    fit (year_check), that match is kept."""
    reviews = load_reviews(path)
    if not reviews:
        return
    con.execute("CREATE OR REPLACE TEMP TABLE _saved_reviews (raw_name VARCHAR, source VARCHAR, method VARCHAR, gsis_id VARCHAR)")
    con.executemany("INSERT INTO _saved_reviews VALUES (?, ?, ?, ?)",
                    [(r["raw_name"], r["source"], r["method"], r["gsis_id"] or None) for r in reviews.values()])
    moved = con.execute("""
        UPDATE _saved_reviews s SET gsis_id = p.gsis_id
        FROM dim_players p
        WHERE p.esb_id = s.gsis_id AND p.gsis_id <> s.gsis_id
          AND NOT EXISTS (SELECT 1 FROM dim_players q WHERE q.gsis_id = s.gsis_id)
    """).fetchone()[0]
    if moved:
        console.print(f"  [green]✓[/green] Saved reviews: {moved:,} moved from a temporary rookie id to the real gsis_id")
    # Rejected names the build now matches confidently; the match wins only
    # if the years fit (common names often match a different, same-named man).
    confident = con.execute("""
        SELECT s.raw_name, s.source, nr.resolved_gsis_id
        FROM _saved_reviews s JOIN name_resolution nr USING (raw_name, source)
        WHERE s.gsis_id IS NULL AND nr.method IN ('id_anchor', 'fuzzy')
    """).fetchall()
    superseded = [(raw, src) for raw, src, gsis_id in confident
                  if year_check(match_context(con, raw, src, gsis_id)) == "fit"]
    if superseded:
        con.executemany("DELETE FROM _saved_reviews WHERE raw_name = ? AND source = ?", superseded)
    applied = con.execute("""
        UPDATE name_resolution nr
        SET method = s.method,
            resolved_gsis_id = s.gsis_id,
            canonical_name = p.display_name,
            confidence = CASE WHEN s.gsis_id IS NULL THEN 0.0 ELSE 1.0 END
        FROM _saved_reviews s LEFT JOIN dim_players p ON p.gsis_id = s.gsis_id
        WHERE nr.raw_name = s.raw_name AND nr.source = s.source
          AND (s.gsis_id IS NULL OR p.gsis_id IS NOT NULL)
    """).fetchone()[0]
    con.execute("DROP TABLE _saved_reviews")
    console.print(f"  [green]✓[/green] Saved reviews: {applied:,} of {len(reviews):,} applied")
    if superseded:
        console.print(f"  [green]✓[/green] Saved reviews: {len(superseded):,} rejections set aside, "
                      "the build now matches those names confidently and the years fit")


def export_reviews(con: duckdb.DuckDBPyConnection, path: Path | None = None) -> int:
    """Save every reviewed row currently in name_resolution to the reviews file."""
    rows = con.execute(f"""
        SELECT raw_name, source, method, resolved_gsis_id FROM name_resolution
        WHERE method IN {REVIEWED_METHODS}
    """).fetchall()
    save_reviews(rows, path)
    return len(rows)


def get_review_candidates(con: duckdb.DuckDBPyConnection) -> list[tuple]:
    """Return rows flagged for manual review, ordered by confidence desc."""
    return con.execute("""
        SELECT raw_name, source, resolved_gsis_id, canonical_name, confidence
        FROM name_resolution
        WHERE method = 'fuzzy_review'
        ORDER BY source, confidence DESC
    """).fetchall()


# ── Year check ───────────────────────────────────────────────────────────────
# A name from a ref table and the player it was matched to should line up in
# time: a combine or draft year is the player's draft/rookie year, no contract
# is signed before his career, a trade happens during it. Checking past reviews
# this way caught about 1 in 4 accepted matches as wrong. A conflict is final
# (ai-review records year_rejected), so a rule only says "conflict" when the
# years rule the player out; when they can't tell, it says "unknown".

_REF_CONTEXT = {
    "ref_combine":     ("combine year",
                        "SELECT min(season), any_value(pos), any_value(school) FROM ref_combine WHERE player_name = ?"),
    "ref_draft_picks": ("draft year",
                        "SELECT min(season), any_value(position), any_value(college) FROM ref_draft_picks WHERE player_name = ?"),
    "ref_contracts":   ("first contract signed",
                        "SELECT min(nullif(year_signed, 0)), any_value(position), NULL FROM ref_contracts WHERE player_name = ?"),
    "ref_trades":      ("first trade",
                        "SELECT min(season), NULL, NULL FROM ref_trades WHERE pfr_name = ?"),
}


def match_context(con: duckdb.DuckDBPyConnection, raw_name: str, source: str, gsis_id: str | None) -> dict:
    """What the source says about raw_name (year, position, school) and what
    dim_players says about the suggested player."""
    ctx = {"source": source, "year_label": None, "ref_year": None, "ref_position": None, "ref_college": None,
           "player_name": None, "draft_year": None, "rookie_year": None, "position": None, "college": None}
    if source in _REF_CONTEXT:
        ctx["year_label"], sql = _REF_CONTEXT[source]
        row = con.execute(sql, [raw_name]).fetchone()
        if row:
            ctx["ref_year"], ctx["ref_position"], ctx["ref_college"] = row
    if gsis_id:
        row = con.execute("SELECT display_name, draft_year, rookie_year, position, college FROM dim_players "
                          "WHERE gsis_id = ?", [gsis_id]).fetchone()
        if row:
            ctx["player_name"], ctx["draft_year"], ctx["rookie_year"], ctx["position"], ctx["college"] = row
    return ctx


def year_check(ctx: dict) -> str:
    """'fit', 'conflict' or 'unknown' (no year on one side)."""
    ref_year, start = ctx["ref_year"], ctx["draft_year"] or ctx["rookie_year"]
    if ctx["source"] in ("ref_contracts", "ref_trades"):
        start = ctx["rookie_year"] or ctx["draft_year"]
    if ref_year is None or start is None:
        return "unknown"
    source = ctx["source"]
    if source in ("ref_combine", "ref_draft_picks"):
        ok = abs(ref_year - start) <= 1
    elif source == "ref_contracts":
        # The earliest contract on file can be a veteran's later deal, so a late
        # one proves nothing; only a contract before his career is a conflict.
        if ref_year > start + 2:
            return "unknown"
        ok = ref_year >= start - 2
    elif source == "ref_trades":
        if ref_year > start + 15:   # a long career, or someone else: can't tell
            return "unknown"
        ok = ref_year >= start - 1
    else:
        return "unknown"
    return "fit" if ok else "conflict"


def describe_years(ctx: dict) -> str:
    """'combine year 2008; Bam Morris: drafted 1994, rookie 1994'."""
    return (f"{ctx['year_label'] or 'year'} {ctx['ref_year'] or '?'}; {ctx['player_name'] or '?'}: "
            f"drafted {ctx['draft_year'] or '?'}, rookie {ctx['rookie_year'] or '?'}")


def accept_match(con: duckdb.DuckDBPyConnection, raw_name: str, source: str, gsis_id: str,
                 force: bool = False) -> None:
    """Manually accept a fuzzy_review match, promoting it to 'manual'. Refused
    when the years conflict (see year_check) unless force."""
    canonical = con.execute(
        "SELECT display_name FROM dim_players WHERE gsis_id = ?", [gsis_id]
    ).fetchone()
    if not canonical:
        raise ValueError(f"gsis_id {gsis_id!r} not found in dim_players")
    ctx = match_context(con, raw_name, source, gsis_id)
    if not force and year_check(ctx) == "conflict":
        raise ValueError(f"years don't fit ({describe_years(ctx)}); use --force if it really is him")
    con.execute("""
        UPDATE name_resolution
        SET resolved_gsis_id = ?, canonical_name = ?, method = 'manual', confidence = 1.0
        WHERE raw_name = ? AND source = ?
    """, [gsis_id, canonical[0], raw_name, source])
    save_reviews([(raw_name, source, "manual", gsis_id)])


def reject_match(con: duckdb.DuckDBPyConnection, raw_name: str, source: str) -> None:
    """Mark a fuzzy_review match as rejected (no match)."""
    con.execute("""
        UPDATE name_resolution
        SET resolved_gsis_id = NULL, canonical_name = NULL, method = 'rejected', confidence = 0.0
        WHERE raw_name = ? AND source = ?
    """, [raw_name, source])
    save_reviews([(raw_name, source, "rejected", None)])
