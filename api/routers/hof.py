"""Pro Football Hall of Fame: enshrinees and yearly finalists (from profootballhof.com)."""

from typing import Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query

from api.deps import _build_filter, get_db
from api.models.responses import HofEnshrinee, HofEnshrineeDetail, HofFinalist, PaginatedResponse

router = APIRouter(prefix="/hof", tags=["hall of fame"])


@router.get("/enshrinees", response_model=PaginatedResponse[HofEnshrinee])
def list_enshrinees(
    class_year: int | None = None,
    category: Literal["player", "coach", "contributor"] | None = None,
    position: str | None = Query(default=None, description="The Hall's abbreviation: QB, RB, T, DE, CB, HC, ..."),
    team: str | None = Query(default=None, description="Part of a team name, e.g. 'Packers'"),
    name: str | None = None,
    player_id: str | None = Query(default=None, description="gsis_id"),
    limit: int = Query(default=50, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: duckdb.DuckDBPyConnection = Depends(get_db),
):
    """Every Hall of Famer. gsis_id is set for players whose careers reach 1974 or
    later (dim_players' range); older players, coaches and contributors have none."""
    where, params = _build_filter([
        ("class_year = ?", class_year),
        ("category = ?", category),
        ("position = ?", position),
        ("array_to_string(teams, '|') ILIKE ?", f"%{team}%" if team else None),
        ("full_name ILIKE ?", f"%{name}%" if name else None),
        ("gsis_id = ?", player_id),
    ])
    total = db.execute(f"SELECT COUNT(*) FROM ref_hof_enshrinees {where}", params).fetchone()[0]
    rows = db.execute(
        f"SELECT * FROM ref_hof_enshrinees {where} ORDER BY class_year DESC, last_name, full_name LIMIT ? OFFSET ?",
        params + [limit, offset],
    ).fetchall()
    cols = [d[0] for d in db.description]
    data = [HofEnshrinee.model_validate(dict(zip(cols, r))) for r in rows]
    return PaginatedResponse(data=data, total=total, limit=limit, offset=offset)


@router.get("/enshrinees/{hof_slug}", response_model=HofEnshrineeDetail)
def get_enshrinee(hof_slug: str, db: duckdb.DuckDBPyConnection = Depends(get_db)):
    """One Hall of Famer with every year he was a finalist."""
    row = db.execute("SELECT * FROM ref_hof_enshrinees WHERE hof_slug = ?", [hof_slug]).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Hall of Famer not found")
    cols = [d[0] for d in db.description]
    out = HofEnshrineeDetail.model_validate(dict(zip(cols, row)))
    rows = db.execute("SELECT * FROM ref_hof_finalists WHERE hof_slug = ? ORDER BY class_year", [hof_slug]).fetchall()
    cols = [d[0] for d in db.description]
    out.finalist_history = [HofFinalist.model_validate(dict(zip(cols, r))) for r in rows]
    return out


@router.get("/finalists", response_model=PaginatedResponse[HofFinalist])
def list_finalists(
    class_year: int | None = None,
    category: Literal["modern", "senior", "contributor", "coach", "coach_contributor"] | None = None,
    elected: bool | None = None,
    name: str | None = None,
    player_id: str | None = Query(default=None, description="gsis_id"),
    hof_slug: str | None = None,
    limit: int = Query(default=50, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: duckdb.DuckDBPyConnection = Depends(get_db),
):
    """Every year's finalists, 1971 on: category, how many times a finalist, and
    whether elected. hof_slug links a finalist to the enshrinee he became."""
    where, params = _build_filter([
        ("class_year = ?", class_year),
        ("category = ?", category),
        ("elected = ?", elected),
        ("name ILIKE ?", f"%{name}%" if name else None),
        ("gsis_id = ?", player_id),
        ("hof_slug = ?", hof_slug),
    ])
    total = db.execute(f"SELECT COUNT(*) FROM ref_hof_finalists {where}", params).fetchone()[0]
    rows = db.execute(
        f"SELECT * FROM ref_hof_finalists {where} ORDER BY class_year DESC, elected DESC, name LIMIT ? OFFSET ?",
        params + [limit, offset],
    ).fetchall()
    cols = [d[0] for d in db.description]
    data = [HofFinalist.model_validate(dict(zip(cols, r))) for r in rows]
    return PaginatedResponse(data=data, total=total, limit=limit, offset=offset)
