"""Pro Football Hall of Fame: page parsing, finalist linking, gsis_id matching, API."""
import json
from datetime import date

import duckdb
import httpx
import polars as pl
import pytest
from fastapi.testclient import TestClient

from pipeline.bronze import hof as bronze_hof
from pipeline.gold import hof as gold_hof
from pipeline.gold import loader, name_resolver
from pipeline.gold.schema import SCHEMA_SQL
from pipeline.silver.hof import (
    clean_hof_enshrinees,
    clean_hof_finalists,
    enshrinee_category,
    parse_finalist_cell,
)

FINALISTS_PAGE = """
<div><span class="d3-ty-h5">2020</span><div class="w-full html-content"><!-- x-tinymce/html --><table border="1"><tbody>
<tr><td><strong>*JIM COVERT</strong></td><td>~<strong>JIMMY JOHNSON</strong>&nbsp;(2)</td><td>Steve Atwater(2 )</td></tr>
<tr><td>&nbsp;</td><td>*Cecil Isbell</td><td></td></tr>
</tbody></table></div></div>
<div><span class="d3-ty-h5">2015</span><div class="w-full html-content"><table border="1"><tbody>
<tr><td>Jimmy Johnson</td><td>#<strong>RON WOLF</strong></td></tr>
</tbody></table></div></div>
<div><span class="d3-ty-h5">1994</span><div class="w-full html-content"><table border="1"><tbody>
<tr><td><strong>JIMMY JOHNSON</strong></td><td><strong>*RED BADGRO</strong> (3)</td></tr>
</tbody></table></div></div>
"""


def _person(slug, name, first, last, cls, positions, draft_year="", colleges="", teams=""):
    return {"slug": slug, "url": f"https://www.profootballhof.com/players/{slug}", "title": name,
            "fields": {"playerId": "1", "fullName": name, "firstName": first, "lastName": last,
                       "playerClass": str(cls), "positions": positions, "teams": teams, "colleges": colleges,
                       "draftYear": draft_year, "height": "0", "weight": "0", "deceased": False,
                       "birthDate": "0001-01-01T00:00:00.0000000+00:00"}}


PEOPLE = [
    _person("jimmy-johnson", "Jimmy Johnson", "Jimmy", "Johnson", 1994, "Cornerback;CB;1", "1961",
            "UCLA", "San Francisco 49ers"),
    _person("jimmy-johnson-coach", "Jimmy Johnson", "Jimmy", "Johnson", 2020,
            "Coaches (1);HC;0|Coaches;HC;1", teams="Dallas Cowboys|Miami Dolphins"),
    _person("jimbo-covert", "Jimbo Covert", "Jimbo", "Covert", 2020, "Tackle;T;1", "1983", "Pittsburgh",
            "Chicago Bears"),
    _person("morris-red-badgro", "Morris 'Red' Badgro", "Morris", "Badgro", 1994, "End;E;1"),
    _person("ron-wolf", "Ron Wolf", "Ron", "Wolf", 2015, "Contributors;Contributor;1|Contributors (1);Contributor;0"),
]


def _enshrinees_page(people):
    payload = json.dumps({"initialSearchResultItems": people})
    # The page streams its data as JSON strings in self.__next_f.push calls.
    half = len(payload) // 2
    return "".join(f"<script>self.__next_f.push([1,{json.dumps(part)}])</script>"
                   for part in (payload[:half], payload[half:]))


@pytest.fixture
def silver():
    fin = clean_hof_finalists(bronze_hof.parse_finalists(FINALISTS_PAGE))
    ens = clean_hof_enshrinees(bronze_hof.parse_enshrinees(_enshrinees_page(PEOPLE)))
    return fin, ens


@pytest.mark.parametrize("cell, expected", [
    ("*ROGER CRAIG (3)", ("Roger Craig", "senior", 3, True)),
    ("Ray Guy(2 )", ("Ray Guy", "modern", 2, False)),
    ('DICK "NIGHT TRAIN"LANE(4)', ('Dick "Night Train" Lane', "modern", 4, True)),
    ("DeMARCUS WARE (2)", ("DeMarcus Ware", "modern", 2, True)),
    ("*STEVE McMICHAEL", ("Steve McMichael", "senior", 1, True)),
    ("#Ralph Hay (2)", ("Ralph Hay", "contributor", 2, False)),
    ("~Mike Holmgren (2)", ("Mike Holmgren", "coach", 2, False)),
    ("^DON CORYELL (7)", ("Don Coryell", "coach_contributor", 7, True)),
    ("Ralph Wilson, Jr.", ("Ralph Wilson, Jr.", "modern", 1, False)),
])
def test_finalist_cells(cell, expected):
    p = parse_finalist_cell(cell)
    assert (p["name"], p["category"], p["finalist_number"], p["marked_elected"]) == expected


@pytest.mark.parametrize("positions, category", [
    ("Cornerback;CB;1|Defensive Backs;DB;0", "player"),
    ("Coach;HC;1", "coach"),
    ("Coaches;HC;0", "coach"),                                       # none flagged: first is primary
    ("New page;;1|Contributors;Contributor;0", "contributor"),       # junk entry skipped
    ("Quarterback;QB;1|Coach;Coach;0", "player"),                    # the Hall lists him as a QB first
    ("Coach;Coach;1|Contributor;Contributor;0", "coach"),
])
def test_enshrinee_category(positions, category):
    assert enshrinee_category(positions) == category


def test_pages_parse(silver):
    fin, ens = silver
    assert fin.height == 8  # blank cells dropped
    assert sorted(fin["class_year"].unique().to_list()) == [1994, 2015, 2020]
    row = ens.filter(pl.col("hof_slug") == "jimbo-covert").row(0, named=True)
    assert (row["class_year"], row["category"], row["position"], row["teams"], row["draft_year"], row["height"]) == \
        (2020, "player", "T", ["Chicago Bears"], 1983, None)
    assert ens.filter(pl.col("hof_slug") == "ron-wolf")["category"].item() == "contributor"


def test_finalists_link_to_the_enshrinee_they_became(silver):
    fin, ens = silver
    links = dict(zip(zip(fin["class_year"], fin["name"]), gold_hof.link_finalists(fin, ens)))
    assert links[(1994, "Jimmy Johnson")] == "jimmy-johnson"          # the corner, elected 1994
    assert links[(2020, "Jimmy Johnson")] == "jimmy-johnson-coach"    # the coach, by his ~ prefix
    assert links[(2015, "Jimmy Johnson")] == "jimmy-johnson-coach"    # the corner was in by 2015
    assert links[(1994, "Red Badgro")] == "morris-red-badgro"         # nickname + last name
    assert links[(2020, "Jim Covert")] == "jimbo-covert"              # fuzzy, within the 2020 class
    assert links[(2020, "Cecil Isbell")] is None


@pytest.fixture
def con(tmp_path, monkeypatch, silver):
    fin, ens = silver
    for tag, df in (("hof_finalists", fin), ("hof_enshrinees", ens)):
        (tmp_path / tag).mkdir()
        df.write_parquet(tmp_path / tag / f"{tag}.parquet")
    monkeypatch.setattr(gold_hof, "SILVER_DIR", tmp_path)
    monkeypatch.setattr(name_resolver, "REVIEWS_FILE", tmp_path / "reviews.csv")
    c = duckdb.connect()
    c.execute(SCHEMA_SQL)
    gold_hof.load_ref_hof(c)
    yield c
    c.close()


def test_load_marks_electees_and_counts_finalist_years(con):
    assert con.execute("SELECT name, class_year FROM ref_hof_finalists WHERE elected ORDER BY 2, 1").fetchall() == [
        ("Jimmy Johnson", 1994), ("Morris 'Red' Badgro", 1994), ("Ron Wolf", 2015), ("Jimbo Covert", 2020), ("Jimmy Johnson", 2020)]
    assert con.execute("SELECT times_finalist, first_finalist_year FROM ref_hof_enshrinees "
                       "WHERE hof_slug = 'jimmy-johnson-coach'").fetchone() == (2, 2015)


def _players(con, rows):
    con.executemany("INSERT INTO dim_players (gsis_id, display_name, draft_year, rookie_year, college) "
                    "VALUES (?, ?, ?, ?, ?)", rows)


def test_hof_match_uses_what_the_hall_knows(con):
    _players(con, [
        ("QB", "Ken Anderson", None, 1974, "Augustana"),
        ("DT", "Ken Anderson", None, 1998, "Arkansas"),       # started after the 1996 class
        ("WR1", "Steve Smith", 2001, 2001, "Utah"),
        ("WR2", "Steve Smith", 2007, 2007, "USC"),
        ("RB", "Steve Smith", 1987, 1987, "Penn State"),
        ("OT", "Willie Roaf", 1993, 1993, "Louisiana Tech"),
    ])
    index = name_resolver._build_player_index(con)
    row = lambda name, cls, draft=None, colleges=None: {  # noqa: E731
        "raw_name": name, "class_year": cls, "draft_year": draft, "colleges": colleges,
        "first_name": None, "last_name": None}
    assert name_resolver._hof_match(con, row("Ken Anderson", 1996), index)[::3] == ("QB", "fuzzy")
    # Several Steve Smiths fit; only a college or draft year can pick one.
    assert name_resolver._hof_match(con, row("Steve Smith Sr.", 2022), index)[3] == "fuzzy_review"
    assert name_resolver._hof_match(con, row("Steve Smith", 2022, 2001, ["Utah"]), index)[::3] == ("WR1", "fuzzy")
    # The Hall's draft year is a typo (1973): the right man, but only for review.
    assert name_resolver._hof_match(con, row("Willie Roaf", 2012, 1973), index)[::3] == ("OT", "fuzzy_review")


def test_ids_go_to_players_and_flow_to_their_finalist_rows(con):
    _players(con, [("00-JC", "Jim Covert", 1983, 1983, "Pittsburgh"),
                   ("00-JJ", "Jimmy Johnson", None, 1974, "UCLA")])
    name_resolver.resolve_hof_names(con)
    loader.apply_name_resolution(con)
    assert dict(con.execute("SELECT hof_slug, gsis_id FROM ref_hof_enshrinees").fetchall()) == {
        "jimbo-covert": "00-JC", "jimmy-johnson": "00-JJ",
        "jimmy-johnson-coach": None,     # same name, but coaches are never matched
        "morris-red-badgro": None,       # his class is tried, but he isn't in dim_players
        "ron-wolf": None}
    assert con.execute("SELECT class_year, name, gsis_id FROM ref_hof_finalists "
                       "WHERE gsis_id IS NOT NULL ORDER BY 1").fetchall() == [
        (1994, "Jimmy Johnson", "00-JJ"), (2020, "Jimbo Covert", "00-JC")]


def test_year_check_hof():
    ctx = lambda year, start: {"source": "ref_hof_enshrinees", "ref_year": year,  # noqa: E731
                               "draft_year": start, "rookie_year": start}
    assert name_resolver.year_check(ctx(2012, 1993)) == "fit"
    assert name_resolver.year_check(ctx(2012, 2009)) == "conflict"  # couldn't have retired 5 years before


def test_import_keeps_the_last_file_when_a_fetch_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(bronze_hof, "BRONZE_DIR", tmp_path)
    monkeypatch.setattr(bronze_hof, "_MIN_ENSHRINEES", 1)
    monkeypatch.setattr(bronze_hof, "_MIN_FINALIST_YEARS", 1)
    pages = {bronze_hof.HOF_ENSHRINEES_URL: _enshrinees_page(PEOPLE), bronze_hof.HOF_FINALISTS_URL: FINALISTS_PAGE}
    monkeypatch.setattr(bronze_hof, "_fetch", lambda url: pages[url])
    assert bronze_hof.import_hof(force=True) == {"hof_enshrinees": 1, "hof_finalists": 1}
    assert bronze_hof.import_hof() == {"hof_enshrinees": 0, "hof_finalists": 0}  # fresh: not fetched again

    def down(url):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(bronze_hof, "_fetch", down)
    assert bronze_hof.import_hof(force=True) == {"hof_enshrinees": 0, "hof_finalists": 0}
    monkeypatch.setattr(bronze_hof, "_fetch", lambda url: "<html>redesigned</html>")
    assert bronze_hof.import_hof(force=True) == {"hof_enshrinees": 0, "hof_finalists": 0}
    assert pl.read_parquet(tmp_path / "hof_enshrinees" / "hof_enshrinees.parquet").height == len(PEOPLE)


def test_api(con):
    from api.deps import get_db
    from api.main import app
    app.dependency_overrides[get_db] = lambda: con
    try:
        client = TestClient(app)
        r = client.get("/v1/hof/enshrinees", params={"team": "dolphins"}).json()
        assert [d["hof_slug"] for d in r["data"]] == ["jimmy-johnson-coach"]
        r = client.get("/v1/hof/finalists", params={"class_year": 2020, "elected": True}).json()
        assert {d["name"] for d in r["data"]} == {"Jimbo Covert", "Jimmy Johnson"}
        r = client.get("/v1/hof/enshrinees/jimmy-johnson-coach").json()
        assert [(f["class_year"], f["elected"]) for f in r["finalist_history"]] == [(2015, False), (2020, True)]
        assert client.get("/v1/hof/enshrinees/nobody").status_code == 404
    finally:
        app.dependency_overrides.clear()
