from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
DATA_DIR = REPO_ROOT / "data"
BRONZE_DIR = DATA_DIR / "bronze"
SILVER_DIR = DATA_DIR / "silver"
GOLD_DB = DATA_DIR / "nfl.duckdb"
LAST_RUN_COUNTS_FILE = DATA_DIR / "last_run_counts.json"

NFLVERSE_REPO = "nflverse/nflverse-data"
NFLVERSE_RELEASES_URL = "https://github.com/nflverse/nflverse-data/releases/download"

# All release tags in nflverse-data, ordered from smallest to largest
RELEASE_TAGS = [
    "teams",
    "players",
    "players_components",
    "combine",
    "draft_picks",
    "contracts",
    "officials",
    "trades",
    "schedules",
    "rosters",
    "weekly_rosters",
    "depth_charts",
    "snap_counts",
    "injuries",
    "player_stats",
    "pbp_participation",
    "nextgen_stats",
    "espn_data",
    "pfr_advstats",
    "ftn_charting",
    "stats_player",
    "stats_team",
    "misc",
    "pbp",
]

# Tags that are expensive (large per-season files) — download last
LARGE_TAGS = {"pbp", "stats_player", "stats_team"}

# Local historical sources (Pro-Football-Reference scrapes, 1970+), not part
# of the nflverse releases. Ingestion is a no-op if these paths aren't mounted.
EXTERNAL_GAMELOGS_DIR = Path("/Volumes/16tbArchive/nfl-data/game-logs")
# Scoring CSVs: the nfldata.org web copy (1970-2007), else the archive volume
# (1970-1997 only). 1999+ seasons overlap nflverse play-by-play (fact_plays),
# but are kept as the same summary shape for 1970-2007 consistency.
EXTERNAL_SCORING_DIR = next(
    (p for p in (
        Path.home() / "web/nfldata.org/game-scoring",
        Path("/Volumes/16tbArchive/nfl-data/game_scoring"),
    ) if p.exists()),
    Path("/Volumes/16tbArchive/nfl-data/game_scoring"),
)
SCORING_MAX_SEASON = 2007
# Per-game play-by-play CSVs written by scripts/scrape-pfr-pbp.mjs (gitignored);
# complete seasons are imported into committed bronze parquet.
SCRAPED_PBP_DIR = DATA_DIR / "scraped" / "pfr_pbp"
SCRAPED_BOXSCORE_DIR = DATA_DIR / "scraped" / "pfr_boxscore"
LOCAL_TAGS = [
    "historical_gamelogs", "historical_scoring", "historical_pbp", "historical_game_info", "nfl_elo",
    "hof_enshrinees", "hof_finalists",
]

# FiveThirtyEight game-by-game Elo/QB-Elo ratings, 1920-2022. The original
# projects.fivethirtyeight.com host was decommissioned (ABC News/Disney shut
# down 538's data projects in 2023); fetched from a Wayback Machine snapshot.
NFL_ELO_URL = "http://web.archive.org/web/20230427025725/https://projects.fivethirtyeight.com/nfl-api/nfl_elo.csv"

# Pro Football Hall of Fame: every enshrinee, and every year's finalists since
# 1971 (pipeline/bronze/hof.py). The pages change once a year, after each class
# is announced, so they are re-fetched at most this often.
HOF_ENSHRINEES_URL = "https://www.profootballhof.com/hall-of-famers/"
HOF_FINALISTS_URL = "https://www.profootballhof.com/hall-of-famers/hall-of-famers-yearly-finalists"
HOF_REFRESH_DAYS = 7
