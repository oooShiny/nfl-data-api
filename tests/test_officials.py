import duckdb
import polars as pl

from pipeline.gold import loader
from pipeline.gold.schema import SCHEMA_SQL


def test_ref_officials_loads_nflverse_ids_and_week(tmp_path, monkeypatch):
    silver = tmp_path / "officials"
    silver.mkdir()
    pl.DataFrame({
        "game_id": ["2026_01_NE_SEA", "2026_01_NE_SEA", "2026_01_NE_SEA"],
        "official_name": ["Adrian Hill", "Roy Ellison", None],
        "position": ["Referee", "Replay Official", "Umpire"],
        "jersey_number": [29, None, 81],
        "official_id": ["OFF0439", "OFF0800", None],
        "season": [2026, 2026, 2026],
        "season_type": ["REG", "REG", "REG"],
        "week": [1, 1, 1],
    }).write_parquet(silver / "officials.parquet")
    monkeypatch.setattr(loader, "SILVER_DIR", tmp_path)

    con = duckdb.connect()
    con.execute(SCHEMA_SQL)
    loader.load_ref_officials(con)
    rows = con.execute(
        "SELECT game_id, official_id, position, season_type, week FROM ref_officials ORDER BY official_id"
    ).fetchall()
    assert rows == [
        ("2026_01_NE_SEA", "OFF0439", "Referee", "REG", 1),
        ("2026_01_NE_SEA", "OFF0800", "Replay Official", "REG", 1),
    ]
