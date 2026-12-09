"""A small local web page for the name matches that need a person to decide
(name_resolution rows with method 'fuzzy_review'). `nfl review-ui` serves it
on localhost; each decision goes through accept_match / reject_match, so it
is written to the database and to data/name_resolution_reviews.csv exactly
as `nfl accept` / `nfl reject` would.

Standard library only: one HTML page and four JSON endpoints.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import duckdb

from pipeline.gold.name_resolver import (
    accept_match, describe_years, match_context, reject_match, year_check,
)


def pending(con: duckdb.DuckDBPyConnection) -> list[dict]:
    """Every fuzzy_review row with what the source and dim_players say about it."""
    rows = con.execute("""
        SELECT raw_name, source, resolved_gsis_id, canonical_name, confidence
        FROM name_resolution WHERE method = 'fuzzy_review'
        ORDER BY source, confidence DESC, raw_name
    """).fetchall()
    out = []
    for raw_name, source, gsis_id, canonical, confidence in rows:
        ctx = match_context(con, raw_name, source, gsis_id)
        out.append({
            "raw_name": raw_name, "source": source, "gsis_id": gsis_id,
            "canonical_name": canonical, "confidence": round((confidence or 0) * 100, 1),
            "year_check": year_check(ctx), "years": describe_years(ctx),
            "ref": {"label": ctx["year_label"], "year": ctx["ref_year"],
                    "position": ctx["ref_position"], "college": ctx["ref_college"]},
            "player": {"name": ctx["player_name"], "draft_year": ctx["draft_year"],
                       "rookie_year": ctx["rookie_year"], "position": ctx["position"],
                       "college": ctx["college"]},
        })
    return out


def search_players(con: duckdb.DuckDBPyConnection, q: str, limit: int = 15) -> list[dict]:
    """Players whose name contains q (case ignored), most recent first."""
    rows = con.execute("""
        SELECT gsis_id, display_name, position, college, draft_year, rookie_year
        FROM dim_players WHERE display_name ILIKE ?
        ORDER BY coalesce(rookie_year, draft_year) DESC NULLS LAST, display_name
        LIMIT ?
    """, [f"%{q}%", limit]).fetchall()
    keys = ("gsis_id", "name", "position", "college", "draft_year", "rookie_year")
    return [dict(zip(keys, r)) for r in rows]


def decide(con: duckdb.DuckDBPyConnection, body: dict) -> dict:
    """Apply one decision: {"action": "accept"|"reject", raw_name, source,
    gsis_id (accept), force (accept despite a year conflict)}."""
    raw_name, source, action = body.get("raw_name"), body.get("source"), body.get("action")
    if not raw_name or not source:
        raise ValueError("raw_name and source are required")
    still_pending = con.execute(
        "SELECT 1 FROM name_resolution WHERE raw_name = ? AND source = ? AND method = 'fuzzy_review'",
        [raw_name, source]).fetchone()
    if not still_pending:
        raise ValueError(f"{raw_name!r} ({source}) is no longer pending")
    if action == "accept":
        if not body.get("gsis_id"):
            raise ValueError("gsis_id is required to accept")
        accept_match(con, raw_name, source, body["gsis_id"], force=bool(body.get("force")))
    elif action == "reject":
        reject_match(con, raw_name, source)
    else:
        raise ValueError(f"unknown action {action!r}")
    return {"ok": True}


def make_handler(con: duckdb.DuckDBPyConnection):
    lock = threading.Lock()  # one DuckDB connection, one request at a time

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _send(self, status: int, body, content_type: str = "application/json") -> None:
            data = body.encode() if isinstance(body, str) else json.dumps(body, default=str).encode()
            self.send_response(status)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _local_host(self) -> bool:
            # Refuse other hostnames (DNS rebinding): only localhost/127.0.0.1.
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            return host in ("localhost", "127.0.0.1")

        def do_GET(self):
            if not self._local_host():
                return self._send(403, {"error": "forbidden"})
            url = urlparse(self.path)
            with lock:
                if url.path == "/":
                    return self._send(200, PAGE, "text/html")
                if url.path == "/api/pending":
                    return self._send(200, pending(con))
                if url.path == "/api/players":
                    q = (parse_qs(url.query).get("q") or [""])[0].strip()
                    return self._send(200, search_players(con, q) if len(q) >= 2 else [])
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._local_host():
                return self._send(403, {"error": "forbidden"})
            if urlparse(self.path).path != "/api/decide":
                return self._send(404, {"error": "not found"})
            # Only this page may post: a page on another site can't make the
            # browser send a JSON content type without a preflight we never answer.
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self._send(415, {"error": "expected application/json"})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                with lock:
                    return self._send(200, decide(con, body))
            except (ValueError, json.JSONDecodeError) as exc:
                return self._send(400, {"error": str(exc)})

    return Handler


def serve(db_path: str, port: int = 8765) -> ThreadingHTTPServer:
    con = duckdb.connect(db_path)
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(con))


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Name match review</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root { --bg:#f6f7f9; --card:#fff; --text:#1d2330; --muted:#667085; --line:#e3e6eb;
          --ok:#1a7f4b; --okbg:#e6f4ec; --bad:#b42318; --badbg:#fdecea; --warn:#93600a; --warnbg:#fdf3e1; --accent:#2f5bd3; }
  @media (prefers-color-scheme: dark) {
    :root { --bg:#14171c; --card:#1d2129; --text:#e6e8ec; --muted:#98a2b3; --line:#2c323d;
            --ok:#5fd19a; --okbg:#173326; --bad:#ff8a80; --badbg:#3a1d1b; --warn:#f2c065; --warnbg:#3a2e15; --accent:#86a8ff; }
  }
  * { box-sizing:border-box; }
  body { margin:0; font:15px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background:var(--bg); color:var(--text); }
  header { position:sticky; top:0; z-index:2; background:var(--bg); border-bottom:1px solid var(--line);
           padding:12px 20px; display:flex; gap:16px; align-items:center; flex-wrap:wrap; }
  h1 { font-size:17px; margin:0; }
  .count { color:var(--muted); }
  select, input { font:inherit; color:inherit; background:var(--card); border:1px solid var(--line); border-radius:6px; padding:5px 8px; }
  .keys { margin-left:auto; color:var(--muted); font-size:13px; }
  kbd { border:1px solid var(--line); border-bottom-width:2px; border-radius:4px; padding:0 5px; font-size:12px; background:var(--card); }
  main { max-width:860px; margin:18px auto; padding:0 16px 60px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 16px; margin-bottom:12px; }
  .card.current { border-color:var(--accent); box-shadow:0 0 0 2px color-mix(in srgb, var(--accent) 25%, transparent); }
  .top { display:flex; justify-content:space-between; gap:10px; align-items:baseline; }
  .src { color:var(--muted); font-size:13px; }
  .pair { display:grid; grid-template-columns:1fr 1fr; gap:14px; margin:10px 0; }
  .side h3 { margin:0 0 2px; font-size:16px; }
  .side .lbl { color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.04em; }
  .side .facts { color:var(--muted); font-size:14px; }
  .badge { font-size:12px; padding:2px 8px; border-radius:999px; white-space:nowrap; }
  .fit { color:var(--ok); background:var(--okbg); } .conflict { color:var(--bad); background:var(--badbg); }
  .unknown { color:var(--warn); background:var(--warnbg); }
  .actions { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
  button { font:inherit; border:1px solid var(--line); background:var(--card); color:var(--text); border-radius:6px; padding:5px 12px; cursor:pointer; }
  button.accept { border-color:var(--ok); color:var(--ok); } button.reject { border-color:var(--bad); color:var(--bad); }
  button:hover { filter:brightness(.96); }
  a { color:var(--accent); font-size:13px; }
  .other { margin-top:10px; display:none; } .other.open { display:block; }
  .results div { padding:5px 8px; border-radius:6px; cursor:pointer; } .results div:hover { background:var(--bg); }
  .msg { color:var(--bad); font-size:13px; margin-top:6px; }
  .empty { text-align:center; color:var(--muted); padding:60px 0; }
  .done { opacity:.55; }
</style>
</head>
<body>
<header>
  <h1>Name match review</h1>
  <span class="count" id="count"></span>
  <select id="source"><option value="">All sources</option></select>
  <select id="check"><option value="">Any years</option><option value="fit">Years fit</option>
    <option value="unknown">Years unknown</option><option value="conflict">Years conflict</option></select>
  <span class="keys"><kbd>A</kbd> accept · <kbd>R</kbd> reject · <kbd>S</kbd> skip · <kbd>O</kbd> other player · <kbd>J</kbd>/<kbd>K</kbd> move</span>
</header>
<main id="list"></main>
<script>
let rows = [], cur = 0;
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fact = (...xs) => xs.filter(x => x !== null && x !== undefined && x !== "").map(esc).join(" · ") || "—";
const label = {fit:"years fit", unknown:"years unknown", conflict:"years conflict"};

async function load() {
  rows = await (await fetch("/api/pending")).json();
  const sources = [...new Set(rows.map(r => r.source))];
  $("#source").innerHTML = '<option value="">All sources</option>' + sources.map(s => `<option>${esc(s)}</option>`).join("");
  render();
}
function visible() {
  const s = $("#source").value, c = $("#check").value;
  return rows.filter(r => !r.done && (!s || r.source === s) && (!c || r.year_check === c));
}
function render() {
  const v = visible();
  $("#count").textContent = `${v.length} to review · ${rows.filter(r => r.done).length} decided this session`;
  if (!v.length) { $("#list").innerHTML = '<div class="empty">Nothing left to review here.</div>'; return; }
  cur = Math.min(cur, v.length - 1);
  $("#list").innerHTML = v.map((r, i) => `
    <div class="card ${i === cur ? "current" : ""}" data-i="${i}">
      <div class="top"><span class="src">${esc(r.source)} · ${r.confidence}% name similarity</span>
        <span class="badge ${r.year_check}">${label[r.year_check]}</span></div>
      <div class="pair">
        <div class="side"><div class="lbl">In ${esc(r.source.replace("ref_", ""))}</div><h3>${esc(r.raw_name)}</h3>
          <div class="facts">${fact(r.ref.label && r.ref.year ? `${r.ref.label} ${r.ref.year}` : null, r.ref.position, r.ref.college)}</div>
          <a href="https://www.pro-football-reference.com/search/search.fcgi?search=${encodeURIComponent(r.raw_name)}" target="_blank" rel="noopener">Search PFR</a></div>
        <div class="side"><div class="lbl">Suggested player</div><h3>${esc(r.player.name || r.canonical_name)}</h3>
          <div class="facts">${fact(r.player.draft_year ? `drafted ${r.player.draft_year}` : null, r.player.rookie_year ? `rookie ${r.player.rookie_year}` : null, r.player.position, r.player.college)}</div>
          <a href="https://www.pro-football-reference.com/search/search.fcgi?search=${encodeURIComponent(r.player.name || r.canonical_name || "")}" target="_blank" rel="noopener">Search PFR</a>
          <span class="src"> ${esc(r.gsis_id)}</span></div>
      </div>
      <div class="actions">
        <button class="accept" onclick="act(${i}, 'accept')">Accept</button>
        <button class="reject" onclick="act(${i}, 'reject')">Reject (no match)</button>
        <button onclick="skip(${i})">Skip</button>
        <button onclick="toggleOther(${i})">Different player…</button>
      </div>
      <div class="other" id="other-${i}">
        <input placeholder="Search players by name" oninput="search(${i}, this.value)" style="width:100%">
        <div class="results" id="res-${i}"></div>
      </div>
      <div class="msg" id="msg-${i}"></div>
    </div>`).join("");
  document.querySelector(".card.current")?.scrollIntoView({block: "nearest"});
}
async function post(body) {
  const r = await fetch("/api/decide", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.statusText);
}
async function act(i, action, gsis_id) {
  const r = visible()[i]; if (!r) return;
  const body = {action, raw_name: r.raw_name, source: r.source, gsis_id: gsis_id || r.gsis_id};
  if (action === "accept" && !gsis_id && r.year_check === "conflict") {
    if (!confirm(`The years don't fit (${r.years}). Accept anyway?`)) return;
    body.force = true;
  }
  try { await post(body); r.done = true; cur = i; render(); }
  catch (e) {
    if (action === "accept" && /years don't fit/.test(e.message) && confirm(`${e.message}\n\nAccept anyway?`)) {
      body.force = true;
      try { await post(body); r.done = true; cur = i; render(); return; } catch (e2) { e = e2; }
    }
    $("#msg-" + i).textContent = e.message;
  }
}
function skip(i) { const v = visible(); const [r] = v.splice(i, 1); rows.splice(rows.indexOf(r), 1); rows.push(r); cur = i; render(); }
function toggleOther(i) { const el = $("#other-" + i); el.classList.toggle("open"); el.querySelector("input")?.focus(); }
let searchTimer;
function search(i, q) {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    const res = q.trim().length < 2 ? [] : await (await fetch("/api/players?q=" + encodeURIComponent(q.trim()))).json();
    $("#res-" + i).innerHTML = res.map(p => `<div onclick="act(${i}, 'accept', '${esc(p.gsis_id)}')">
      <b>${esc(p.name)}</b> <span class="src">${fact(p.position, p.college, p.draft_year ? "drafted " + p.draft_year : null, p.rookie_year ? "rookie " + p.rookie_year : null)} · ${esc(p.gsis_id)}</span></div>`).join("")
      || (q.trim().length >= 2 ? '<span class="src">No players found</span>' : "");
  }, 200);
}
document.addEventListener("keydown", e => {
  if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT" || e.metaKey || e.ctrlKey) return;
  const n = visible().length;
  const k = e.key.toLowerCase();
  if (k === "a") act(cur, "accept");
  else if (k === "r") act(cur, "reject");
  else if (k === "s") skip(cur);
  else if (k === "o") { e.preventDefault(); toggleOther(cur); }
  else if (k === "j" || e.key === "ArrowDown") { cur = Math.min(cur + 1, n - 1); render(); }
  else if (k === "k" || e.key === "ArrowUp") { cur = Math.max(cur - 1, 0); render(); }
});
$("#source").onchange = $("#check").onchange = () => { cur = 0; render(); };
load();
</script>
</body>
</html>
"""
