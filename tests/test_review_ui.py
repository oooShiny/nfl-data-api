import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import duckdb
import pytest

from pipeline.gold import name_resolver as nr
from pipeline.gold.schema import SCHEMA_SQL
from pipeline.review_ui import make_handler


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(nr, "REVIEWS_FILE", tmp_path / "reviews.csv")
    c = duckdb.connect()
    c.execute(SCHEMA_SQL)
    c.execute("""INSERT INTO dim_players (gsis_id, display_name, position, college, draft_year, rookie_year) VALUES
        ('00-1', 'Nick Martin', 'C', 'Notre Dame', 2016, 2016),
        ('00-2', 'Bam Morris', 'RB', 'Texas Tech', 1994, 1994),
        ('00-3', 'Nick Martinez', 'LB', 'Texas', 2016, 2016)""")
    c.execute("INSERT INTO ref_combine (season, player_name, pos, school) VALUES "
              "(2016, 'Nickolas Martin', 'C', 'Notre Dame'), (2008, 'Bernard Morris', 'RB', 'Marshall'), "
              "(2016, 'Nicky Martinez', 'LB', 'Texas')")
    c.execute("""INSERT INTO name_resolution VALUES
        ('Nickolas Martin', 'ref_combine', '00-1', 'Nick Martin', 0.85, 'fuzzy_review'),
        ('Bernard Morris',  'ref_combine', '00-2', 'Bam Morris',  0.75, 'fuzzy_review'),
        ('Nicky Martinez',  'ref_combine', '00-1', 'Nick Martin', 0.74, 'fuzzy_review')""")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(c))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", c
    srv.shutdown()
    srv.server_close()
    c.close()


def _get(url):
    with urllib.request.urlopen(url) as r:
        return json.loads(r.read())


def _post(url, body, content_type="application/json"):
    req = urllib.request.Request(url + "/api/decide", data=json.dumps(body).encode(),
                                 headers={"Content-Type": content_type}, method="POST")
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_review_page_lists_pending_with_context(server):
    url, _ = server
    with urllib.request.urlopen(url + "/") as r:
        assert "Name match review" in r.read().decode()
    rows = {r["raw_name"]: r for r in _get(url + "/api/pending")}
    assert set(rows) == {"Nickolas Martin", "Bernard Morris", "Nicky Martinez"}
    assert rows["Nickolas Martin"]["year_check"] == "fit"
    assert rows["Nickolas Martin"]["ref"] == {"label": "combine year", "year": 2016, "position": "C", "college": "Notre Dame"}
    assert rows["Nickolas Martin"]["player"]["college"] == "Notre Dame"
    assert rows["Bernard Morris"]["year_check"] == "conflict"
    assert [p["gsis_id"] for p in _get(url + "/api/players?q=martin")] == ["00-1", "00-3"]


def test_review_page_decisions_are_saved(server):
    url, c = server
    assert _post(url, {"action": "accept", "raw_name": "Nickolas Martin", "source": "ref_combine", "gsis_id": "00-1"})[0] == 200
    # A year conflict is refused unless forced.
    status, body = _post(url, {"action": "accept", "raw_name": "Bernard Morris", "source": "ref_combine", "gsis_id": "00-2"})
    assert status == 400 and "years don't fit" in body["error"]
    assert _post(url, {"action": "reject", "raw_name": "Bernard Morris", "source": "ref_combine"})[0] == 200
    # A different player than the suggestion.
    assert _post(url, {"action": "accept", "raw_name": "Nicky Martinez", "source": "ref_combine", "gsis_id": "00-3"})[0] == 200
    # Deciding twice is refused.
    assert _post(url, {"action": "reject", "raw_name": "Nicky Martinez", "source": "ref_combine"})[0] == 400

    assert c.execute("SELECT raw_name, method, resolved_gsis_id FROM name_resolution ORDER BY 1").fetchall() == [
        ("Bernard Morris", "rejected", None), ("Nickolas Martin", "manual", "00-1"), ("Nicky Martinez", "manual", "00-3")]
    saved = nr.load_reviews()
    assert saved[("Nicky Martinez", "ref_combine")]["gsis_id"] == "00-3"
    assert saved[("Bernard Morris", "ref_combine")]["method"] == "rejected"
    assert _get(url + "/api/pending") == []


def test_review_page_refuses_cross_site_posts(server):
    url, c = server
    status, _ = _post(url, {"action": "reject", "raw_name": "Nickolas Martin", "source": "ref_combine"},
                      content_type="text/plain")
    assert status == 415
    req = urllib.request.Request(url + "/api/pending", headers={"Host": "evil.example"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 403
    assert c.execute("SELECT count(*) FROM name_resolution WHERE method = 'fuzzy_review'").fetchone()[0] == 3
