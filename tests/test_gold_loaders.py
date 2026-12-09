import duckdb
import pytest

from pipeline.gold import loader
from pipeline.gold.schema import SCHEMA_SQL


@pytest.fixture
def con(tmp_path, monkeypatch):
    silver = tmp_path / "silver"
    monkeypatch.setattr(loader, "SILVER_DIR", silver)
    c = duckdb.connect()
    c.execute(SCHEMA_SQL)
    c.execute("""INSERT INTO dim_games (game_id, season, week, game_type, gameday, home_team, away_team) VALUES
        ('2025_01_DAL_PHI', 2025, 1, 'REG', DATE '2025-09-04', 'PHI', 'DAL'),
        ('2025_02_KC_PHI',  2025, 2, 'REG', DATE '2025-09-14', 'PHI', 'KC'),
        ('2025_03_PHI_LA',  2025, 3, 'REG', DATE '2025-09-21', 'LA', 'PHI')""")
    c.execute("INSERT INTO dim_players (gsis_id, display_name, first_name, last_name, position) VALUES "
              "('00-1', 'Jalen Hurts', 'Jalen', 'Hurts', 'QB'), ('00-2', 'Saquon Barkley', 'Saquon', 'Barkley', 'RB')")
    yield c, silver
    c.close()


def _write(c, path, sql):
    path.parent.mkdir(parents=True, exist_ok=True)
    c.execute(f"COPY ({sql}) TO '{path}' (FORMAT parquet)")


def test_depth_charts_snapshot_format_maps_to_game_weeks(con):
    c, silver = con
    # Legacy weekly file for 2024 plus a 2025 snapshot file: an offseason snapshot,
    # one the day before week 1, one before week 2 (with a special-teams listing
    # for the same player), and nothing before week 3.
    _write(c, silver / "depth_charts" / "depth_charts_2024.parquet", """
        SELECT 2024 AS season, 'PHI' AS club_code, 1 AS week, 'REG' AS game_type, '1' AS depth_team,
               'Hurts' AS last_name, 'Jalen' AS first_name, '00-1' AS gsis_id, '1' AS jersey_number,
               'QB' AS position, 'QB' AS depth_position, 'Jalen Hurts' AS full_name""")
    _write(c, silver / "depth_charts" / "depth_charts_2025.parquet", """
        SELECT * FROM (VALUES
          ('2025-06-01T08:00:00Z', 'PHI', 'Old Backup', '9', '00-9', '1', '3WR 1TE', '1', 'Quarterback', 'QB', 1, 1),
          ('2025-09-03T08:00:00Z', 'PHI', 'Jalen Hurts', '1', '00-1', '1', '3WR 1TE', '1', 'Quarterback', 'QB', 1, 1),
          ('2025-09-13T08:00:00Z', 'PHI', 'Jalen Hurts', '1', '00-1', '1', '3WR 1TE', '1', 'Quarterback', 'QB', 1, 1),
          ('2025-09-13T08:00:00Z', 'PHI', 'Saquon Barkley', '2', '00-2', '1', '3WR 1TE', '2', 'Running Back', 'RB', 1, 1),
          ('2025-09-13T08:00:00Z', 'PHI', 'Saquon Barkley', '2', '00-2', '4', 'Special Teams', '20', 'Kick Returner', 'KR', 1, 1)
        ) t(dt, team, player_name, espn_id, gsis_id, pos_grp_id, pos_grp, pos_id, pos_name, pos_abb, pos_slot, pos_rank)""")

    loader.load_fact_depth_charts(c)
    rows = c.execute("""SELECT season, week, club_code, full_name, depth_position, depth_team, position, game_type
                        FROM fact_depth_charts ORDER BY season, week, full_name""").fetchall()
    assert rows == [
        (2024, 1, "PHI", "Jalen Hurts", "QB", 1, "QB", "REG"),
        (2025, 1, "PHI", "Jalen Hurts", "QB", 1, "QB", "REG"),       # day-before snapshot, not the June one
        (2025, 2, "PHI", "Jalen Hurts", "QB", 1, "QB", "REG"),
        (2025, 2, "PHI", "Saquon Barkley", "RB", 1, "RB", "REG"),    # offensive slot preferred over KR
    ]  # week 3 has no snapshot in the prior 7 days, so no rows


# Every source column the stats_player loader reads.
STATS_PLAYER_COLS = """player_id player_display_name team season week season_type game_id completions attempts
passing_yards passing_tds passing_interceptions sacks_suffered sack_yards_lost sack_fumbles sack_fumbles_lost
passing_air_yards passing_yards_after_catch passing_first_downs passing_epa passing_2pt_conversions pacr carries
rushing_yards rushing_tds rushing_fumbles rushing_fumbles_lost rushing_first_downs rushing_epa rushing_2pt_conversions
receptions targets receiving_yards receiving_tds receiving_fumbles receiving_fumbles_lost receiving_air_yards
receiving_yards_after_catch receiving_first_downs receiving_epa receiving_2pt_conversions racr target_share
air_yards_share wopr special_teams_tds fantasy_points fantasy_points_ppr""".split()


def _stats_row(**values):
    base = {c: 0 for c in STATS_PLAYER_COLS}
    base.update(season=2025, week=1, season_type="REG", game_id="2025_01_DAL_PHI", team="PHI")
    base.update(values)
    lit = lambda v: f"'{v}'" if isinstance(v, str) else repr(v)
    return "SELECT " + ", ".join(f"{lit(base[c])} AS {c}" for c in STATS_PLAYER_COLS)


def test_player_game_stats_from_stats_player(con):
    c, silver = con
    _write(c, silver / "stats_player" / "stats_player_week_2025.parquet", " UNION ALL ".join([
        _stats_row(player_id="00-1", player_display_name="Jalen Hurts", completions=20, attempts=30,
                   passing_yards=250, passing_interceptions=1, sacks_suffered=2.0, sack_yards_lost=12,
                   carries=5, rushing_yards=30, fantasy_points=20.5),
        _stats_row(player_id="00-3", player_display_name="Some Linebacker"),
    ]))
    _write(c, silver / "player_stats" / "player_stats_2024.parquet", """
        SELECT '00-1' AS player_id, 2024 AS season, 1 AS week, 'REG' AS season_type, 0.12 AS dakota""")

    loader.load_fact_player_game_stats(c)
    rows = c.execute("""SELECT player_id, recent_team, game_id, passing_yards, interceptions, sacks, sack_yards, carries, dakota
                        FROM fact_player_game_stats""").fetchall()
    # Defender with no offensive production is filtered out; renamed columns map back;
    # dakota comes only from legacy files (none for 2025).
    assert rows == [("00-1", "PHI", "2025_01_DAL_PHI", 250, 1, 2.0, 12, 5, None)]


def test_roster_team_codes_follow_dim_games_before_1999():
    import polars as pl

    from pipeline.silver.cleaners import _clean_rosters

    df = pl.DataFrame({
        "season": [1975, 1975, 1985, 1990, 1970, 1998, 1998, 2005, 2005],
        "team":   ["STL", "LA", "RAM", "PHO", "BOS", "STL", "OAK", "STL", "OAK"],
    })
    # STL is the Cardinals through 1987 and the Rams from 1995; 1999+ uses today's codes.
    assert _clean_rosters(df)["team"].to_list() == ["SLC", "LA", "LA", "PHX", "NE", "STL", "OAK", "LA", "LV"]


def test_ref_team_stats_keeps_playoff_teams_in_reg(tmp_path, monkeypatch):
    import duckdb
    import polars as pl

    from pipeline.gold import loader
    from pipeline.gold.schema import SCHEMA_SQL

    con = duckdb.connect()
    con.execute(SCHEMA_SQL)
    cols = [r[0] for r in con.execute("DESCRIBE ref_team_stats").fetchall()]
    (tmp_path / "stats_team").mkdir()

    def write(kind, rows):
        df = pl.DataFrame([{c: None for c in cols} | r for r in rows],
                          schema={c: (pl.Int64 if c in ("season", "games", "attempts") else pl.Utf8) for c in cols})
        df.write_parquet(tmp_path / "stats_team" / f"stats_team_{kind}_2024.parquet")

    # KC made the playoffs, NYG didn't: nflverse's regpost file has KC only as REG+POST.
    write("reg", [dict(season=2024, team="KC", season_type="REG", attempts=500),
                  dict(season=2024, team="NYG", season_type="REG", attempts=520)])
    write("post", [dict(season=2024, team="KC", season_type="POST", attempts=90)])
    write("regpost", [dict(season=2024, team="KC", season_type="REG+POST", attempts=590),
                      dict(season=2024, team="NYG", season_type="REG", attempts=520)])
    monkeypatch.setattr(loader, "SILVER_DIR", tmp_path)
    loader.load_ref_team_stats(con)

    rows = con.execute("SELECT team, season_type, attempts FROM ref_team_stats ORDER BY 1, 2").fetchall()
    assert rows == [("KC", "POST", 90), ("KC", "REG", 500), ("KC", "REG+POST", 590), ("NYG", "REG", 520)]


def test_player_season_stats_keep_playoff_players_in_reg(tmp_path, monkeypatch):
    import duckdb
    import polars as pl

    from pipeline.gold import loader
    from pipeline.gold.schema import SCHEMA_SQL

    con = duckdb.connect()
    con.execute(SCHEMA_SQL)
    cols = [r[0] for r in con.execute("DESCRIBE fact_player_season_stats").fetchall()]
    (tmp_path / "stats_player").mkdir()

    def write(kind, rows):
        df = pl.DataFrame([{c: None for c in cols} | r for r in rows],
                          schema={c: (pl.Int64 if c in ("season", "games", "attempts") else pl.Utf8) for c in cols})
        df.write_parquet(tmp_path / "stats_player" / f"stats_player_{kind}_2012.parquet")

    # Manning (DEN) played a playoff game, Brees (NO) didn't: the regpost file
    # has Manning only as REG+POST.
    write("reg", [dict(player_id="00-M", season=2012, season_type="REG", recent_team="DEN", attempts=583),
                  dict(player_id="00-B", season=2012, season_type="REG", recent_team="NO", attempts=670)])
    write("post", [dict(player_id="00-M", season=2012, season_type="POST", recent_team="DEN", attempts=43)])
    write("regpost", [dict(player_id="00-M", season=2012, season_type="REG+POST", recent_team="DEN", attempts=626),
                      dict(player_id="00-B", season=2012, season_type="REG", recent_team="NO", attempts=670)])
    monkeypatch.setattr(loader, "SILVER_DIR", tmp_path)
    loader.load_fact_player_season_stats(con)

    rows = con.execute("SELECT player_id, season_type, attempts FROM fact_player_season_stats ORDER BY 1, 2").fetchall()
    assert rows == [("00-B", "REG", 670), ("00-M", "POST", 43), ("00-M", "REG", 583), ("00-M", "REG+POST", 626)]


def test_pfr_adv_keeps_each_players_own_row(tmp_path, monkeypatch):
    import duckdb
    import polars as pl

    from pipeline.gold import loader
    from pipeline.gold.schema import SCHEMA_SQL

    con = duckdb.connect()
    con.execute(SCHEMA_SQL)
    con.execute("INSERT INTO dim_players (gsis_id, display_name, pfr_id) VALUES ('00-T', 'Tim Trade', 'TradTi00')")
    for d in ("pfr_advstats", "rosters", "weekly_rosters"):
        (tmp_path / d).mkdir()
    cols = ["season", "pfr_id", "player", "tm", "age", "pos", "g", "gs", "att", "yds", "td", "x1d",
            "ybc", "ybc_att", "yac", "yac_att", "brk_tkl", "att_br", "loaded"]

    def row(pfr_id, player, tm, g, att):
        return {c: None for c in cols} | dict(season=2024, pfr_id=pfr_id, player=player, tm=tm, g=g, att=att)

    pl.DataFrame([
        # Two players named Dan Long: nflverse gives each id both players' rows.
        row("LongDa01", "Dan Long", "LA", 8, 30), row("LongDa01", "Dan Long", "TEN", 14, 90),
        row("LongDa02", "Dan Long", "LA", 8, 30), row("LongDa02", "Dan Long", "TEN", 14, 90),
        # A traded player: the combined row plus one per team.
        row("TradTi00", "Tim Trade", "2TM", 12, 100), row("TradTi00", "Tim Trade", "MIA", 5, 40),
        row("TradTi00", "Tim Trade", "NYG", 7, 60),
        # No roster entry: the combined row.
        row("NoneNo00", "No Roster", "CHI", 3, 10), row("NoneNo00", "No Roster", "2TM", 6, 20),
    ], schema={c: (pl.Float64 if c not in ("pfr_id", "player", "tm", "pos") else pl.Utf8) for c in cols}
    ).write_parquet(tmp_path / "pfr_advstats" / "advstats_season_rush.parquet")
    # The season roster has the traded player under his last team only (no
    # pfr_id, so matched through dim_players); the weekly roster has both.
    pl.DataFrame({"season": [2024] * 3, "team": ["TEN", "LA", "NYG"], "pfr_id": ["LongDa01", "LongDa02", None],
                  "gsis_id": [None, None, "00-T"]}).write_parquet(tmp_path / "rosters" / "roster_2024.parquet")
    pl.DataFrame({"season": [2024] * 2, "team": ["MIA", "NYG"], "pfr_id": [None, None],
                  "gsis_id": ["00-T", "00-T"]}).write_parquet(tmp_path / "weekly_rosters" / "roster_weekly_2024.parquet")
    monkeypatch.setattr(loader, "SILVER_DIR", tmp_path)
    loader.load_ref_pfr_adv_rush(con)

    rows = con.execute("SELECT pfr_id, team, games, attempts FROM ref_pfr_adv_rush ORDER BY 1").fetchall()
    assert rows == [("LongDa01", "TEN", 14, 90), ("LongDa02", "LA", 8, 30),
                    ("NoneNo00", "2TM", 6, 20), ("TradTi00", "2TM", 12, 100)]


def test_rosters_give_old_players_one_id(con):
    c, silver = con
    c.execute("INSERT INTO dim_players (gsis_id, display_name, birth_date) VALUES "
              "('STE401115', 'John Stephens', DATE '1966-02-23')")
    cols = ("season, team, position, depth_chart_position, jersey_number, status, full_name, "
            "birth_date, height, weight, gsis_id")
    _write(c, silver / "rosters" / "roster_1993.parquet", f"""
        SELECT * FROM (VALUES
          (1993, 'KC', 'RB', 'RB', 0, 'ACT', 'John Stephens', DATE '1966-02-23', 73, 220, NULL::VARCHAR),
          (1993, 'GB', 'RB', 'RB', 0, 'TRC', 'John Stephens', DATE '1966-02-23', 73, 220, NULL),
          (1993, 'GB', 'WR', 'WR', 0, 'ACT', 'Ed West',       DATE '1961-08-02', 73, 220, NULL),
          (1993, 'KC', 'WR', 'WR', 0, 'ACT', 'Ed West',       DATE '1961-08-02', 73, 220, NULL),
          (1993, 'NE', 'WR', 'WR', 0, 'ACT', 'No Birthday',   NULL,              73, 220, NULL)
        ) t({cols}),
        (SELECT NULL::VARCHAR AS college, NULL::INT AS years_exp, NULL::INT AS entry_year,
                NULL::INT AS rookie_year, NULL::VARCHAR AS draft_club, NULL::INT AS draft_number)""")
    loader.load_fact_rosters(c)
    ids = c.execute("SELECT player_name, team, player_id FROM fact_rosters ORDER BY ALL").fetchall()
    by = {(n, t): i for n, t, i in ids}
    # In dim_players (name + birth date): its id on every team.
    assert by[("John Stephens", "KC")] == by[("John Stephens", "GB")] == "STE401115"
    # Not in dim_players: one placeholder across teams.
    assert by[("Ed West", "GB")] == by[("Ed West", "KC")] and by[("Ed West", "GB")].startswith("hist_")
    assert by[("No Birthday", "NE")].startswith("hist_")


def test_name_resolution_applies_only_trusted_matches(con):
    c, _ = con
    c.execute("INSERT INTO ref_combine (season, player_name) VALUES "
              "(2018, 'Jalen Hurts'), (2018, 'Saquon Barkley'), (2018, 'Darius Hurts'), (2018, 'S. Barkley')")
    c.execute("""INSERT INTO name_resolution VALUES
        ('Jalen Hurts',    'ref_combine', '00-1', 'Jalen Hurts',    1.0,  'fuzzy'),
        ('Saquon Barkley', 'ref_combine', '00-2', 'Saquon Barkley', 1.0,  'manual'),
        ('Darius Hurts',   'ref_combine', '00-1', 'Jalen Hurts',    0.75, 'fuzzy_review'),
        ('S. Barkley',     'ref_combine', NULL,   NULL,             0.0,  'rejected')""")
    loader.apply_name_resolution(c)
    assert dict(c.execute("SELECT player_name, player_id FROM ref_combine").fetchall()) == {
        "Jalen Hurts": "00-1", "Saquon Barkley": "00-2", "Darius Hurts": None, "S. Barkley": None}


def test_saved_reviews_survive_a_rebuild(con, tmp_path, monkeypatch):
    from pipeline.gold import name_resolver as nr
    c, _ = con
    monkeypatch.setattr(nr, "REVIEWS_FILE", tmp_path / "reviews.csv")
    c.execute("""INSERT INTO name_resolution VALUES
        ('J. Hurts',     'ref_combine', '00-1', 'Jalen Hurts', 0.80, 'fuzzy_review'),
        ('Darius Hurts', 'ref_combine', '00-1', 'Jalen Hurts', 0.75, 'fuzzy_review'),
        ('S Barkley',    'ref_combine', '00-2', 'Saquon Barkley', 0.80, 'fuzzy_review')""")
    nr.accept_match(c, "J. Hurts", "ref_combine", "00-1")
    nr.reject_match(c, "Darius Hurts", "ref_combine")
    nr.save_reviews([("Gone Player", "ref_combine", "rejected", None),       # name no longer in the data
                     ("S Barkley", "ref_combine", "llm_accepted", "00-404")])  # id not in dim_players

    # A rebuild starts again from fuzzy matching; the saved decisions are re-applied.
    c.execute("UPDATE name_resolution SET method = 'fuzzy_review', confidence = 0.8")
    nr.apply_saved_reviews(c)
    assert c.execute("SELECT raw_name, method, resolved_gsis_id, canonical_name FROM name_resolution ORDER BY 1").fetchall() == [
        ("Darius Hurts", "rejected", None, None),
        ("J. Hurts", "manual", "00-1", "Jalen Hurts"),
        ("S Barkley", "fuzzy_review", "00-2", "Saquon Barkley")]
    assert set(nr.load_reviews()) == {("J. Hurts", "ref_combine"), ("Darius Hurts", "ref_combine"),
                                      ("Gone Player", "ref_combine"), ("S Barkley", "ref_combine")}
    with pytest.raises(ValueError):
        nr.save_reviews([("X", "ref_combine", "fuzzy", "00-1")])


def test_saved_rejection_yields_to_a_confident_new_match(con, tmp_path, monkeypatch):
    from pipeline.gold import name_resolver as nr
    c, _ = con
    monkeypatch.setattr(nr, "REVIEWS_FILE", tmp_path / "reviews.csv")
    # All three were rejected against a wrong suggestion. Since then nflverse
    # added a Jeff Thomas (2020) and a Kevin McGill (2020), so the rebuild
    # matches both names confidently; Darius Hurts still has only an
    # uncertain suggestion.
    c.execute("INSERT INTO dim_players (gsis_id, display_name, rookie_year) VALUES "
              "('00-7', 'Jeff Thomas', 2020), ('00-8', 'Kevin McGill', 2020)")
    c.execute("INSERT INTO ref_combine (season, player_name) VALUES (2020, 'Jeff Thomas')")
    c.execute("INSERT INTO ref_draft_picks (season, round, pick, player_name) VALUES (1981, 5, 120, 'Kevin McGill')")
    c.execute("""INSERT INTO name_resolution VALUES
        ('Jeff Thomas',  'ref_combine',     '00-7', 'Jeff Thomas',  1.00, 'fuzzy'),
        ('Kevin McGill', 'ref_draft_picks', '00-8', 'Kevin McGill', 1.00, 'fuzzy'),
        ('Darius Hurts', 'ref_combine',     '00-1', 'Jalen Hurts',  0.75, 'fuzzy_review')""")
    nr.save_reviews([("Jeff Thomas", "ref_combine", "rejected", None),
                     ("Kevin McGill", "ref_draft_picks", "rejected", None),
                     ("Darius Hurts", "ref_combine", "llm_rejected", None)])

    nr.apply_saved_reviews(c)
    # Jeff Thomas: the new match's years fit, so it wins. Kevin McGill: a 1981
    # draft pick isn't the 2020 player of the same name, so the rejection stands.
    assert c.execute("SELECT raw_name, method, resolved_gsis_id FROM name_resolution ORDER BY 1").fetchall() == [
        ("Darius Hurts", "llm_rejected", None), ("Jeff Thomas", "fuzzy", "00-7"), ("Kevin McGill", "rejected", None)]


def test_saved_accept_follows_a_rookie_to_his_real_gsis_id(con, tmp_path, monkeypatch):
    from pipeline.gold import name_resolver as nr
    c, _ = con
    monkeypatch.setattr(nr, "REVIEWS_FILE", tmp_path / "reviews.csv")
    # Accepted while nflverse listed him under his temporary id; he now has a real one.
    c.execute("INSERT INTO dim_players (gsis_id, display_name, esb_id) VALUES ('00-0041442', 'Jimmy Rolder', 'ROL284567')")
    c.execute("INSERT INTO name_resolution VALUES "
              "('James Rolder', 'ref_combine', '00-0041442', 'Jimmy Rolder', 0.80, 'fuzzy_review')")
    nr.save_reviews([("James Rolder", "ref_combine", "manual", "ROL284567")])

    nr.apply_saved_reviews(c)
    assert c.execute("SELECT method, resolved_gsis_id, canonical_name FROM name_resolution "
                     "WHERE raw_name = 'James Rolder'").fetchone() == ("manual", "00-0041442", "Jimmy Rolder")
    nr.export_reviews(c)
    assert nr.load_reviews()[("James Rolder", "ref_combine")]["gsis_id"] == "00-0041442"


def test_ai_review_and_accept_check_years(con, tmp_path, monkeypatch):
    from pipeline.gold import llm_reviewer, name_resolver as nr
    c, _ = con
    monkeypatch.setattr(nr, "REVIEWS_FILE", tmp_path / "reviews.csv")
    c.execute("UPDATE dim_players SET draft_year = 2020, rookie_year = 2020 WHERE gsis_id = '00-1'")
    c.execute("INSERT INTO dim_players (gsis_id, display_name, rookie_year) VALUES ('00-3', 'Jo Hurts', NULL)")
    c.execute("INSERT INTO ref_combine (season, player_name) VALUES "
              "(2020, 'Jalen Hurts Jr'), (2008, 'James Hurts'), (2020, 'Joseph Hurts'), (2020, 'Jay Hurts')")
    c.execute("""INSERT INTO name_resolution VALUES
        ('Jalen Hurts Jr', 'ref_combine', '00-1', 'Jalen Hurts', 0.85, 'fuzzy_review'),
        ('James Hurts',    'ref_combine', '00-1', 'Jalen Hurts', 0.75, 'fuzzy_review'),
        ('Joseph Hurts',   'ref_combine', '00-3', 'Jo Hurts',    0.75, 'fuzzy_review'),
        ('Jay Hurts',      'ref_combine', '00-1', 'Jalen Hurts', 0.75, 'fuzzy_review')""")

    asked = []
    def fake_model(raw, suggested, source, model=None, context=None):
        asked.append((raw, context["ref_year"], context["draft_year"]))
        return ("NO", "different") if raw == "Jay Hurts" else ("YES", "same")
    monkeypatch.setattr(llm_reviewer, "query_model", fake_model)
    counts, _ = llm_reviewer.run_llm_review(c)

    assert {a[0] for a in asked} == {"Jalen Hurts Jr", "Joseph Hurts", "Jay Hurts"}  # 2008 vs 2020: not asked
    assert ("Jalen Hurts Jr", 2020, 2020) in asked
    assert dict(c.execute("SELECT raw_name, method FROM name_resolution").fetchall()) == {
        "Jalen Hurts Jr": "llm_accepted",   # yes, years fit
        "James Hurts": "year_rejected",     # combine 2008, drafted 2020
        "Joseph Hurts": "fuzzy_review",     # yes, but no year to confirm it
        "Jay Hurts": "llm_rejected"}
    assert (counts["accepted"], counts["year_rejected"], counts["rejected"], counts["uncertain"]) == (1, 1, 1, 1)
    assert {k: r["method"] for k, r in nr.load_reviews().items()} == {
        ("Jalen Hurts Jr", "ref_combine"): "llm_accepted", ("James Hurts", "ref_combine"): "year_rejected",
        ("Jay Hurts", "ref_combine"): "llm_rejected"}

    c.execute("UPDATE name_resolution SET method = 'fuzzy_review' WHERE raw_name = 'James Hurts'")
    with pytest.raises(ValueError, match="years don't fit"):
        nr.accept_match(c, "James Hurts", "ref_combine", "00-1")
    nr.accept_match(c, "James Hurts", "ref_combine", "00-1", force=True)
    assert c.execute("SELECT method FROM name_resolution WHERE raw_name = 'James Hurts'").fetchone()[0] == "manual"


def test_year_check_contracts_only_conflict_before_the_career():
    from pipeline.gold.name_resolver import year_check
    ctx = lambda year: {"source": "ref_contracts", "ref_year": year, "draft_year": 2018, "rookie_year": 2018}
    # Chim Okorafor: earliest contract on file 2023, rookie 2018 -> can't tell, stays pending.
    assert [year_check(ctx(y)) for y in (2014, 2016, 2018, 2020, 2023)] == [
        "conflict", "fit", "fit", "fit", "unknown"]
    trade = lambda year: {"source": "ref_trades", "ref_year": year, "draft_year": 2018, "rookie_year": 2018}
    assert [year_check(trade(y)) for y in (2015, 2017, 2030, 2034)] == ["conflict", "fit", "fit", "unknown"]
