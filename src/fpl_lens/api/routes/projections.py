"""
Projections and reference API routes per Backend Design Â§7.2, Â§11.2.
Serves published projection bundles, player lookups, current gameweeks, fixtures, and player search.
"""

import hashlib
import json
import time
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import APIRouter, Depends, Header, Query, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from fpl_lens.api.deps import get_current_active_user
from fpl_lens.api.errors import AppError
from fpl_lens.db.models import Fixture, Gameweek, Player, PublishedProjection, Team, User
from fpl_lens.db.session import get_db
from fpl_lens.engine.attribution import AttributionEngine
from fpl_lens.logging import logger
from fpl_lens.services.fpl_client import UpstreamUnavailableError, fpl_client
from fpl_lens.services.ingestion import run_bootstrap_job

router = APIRouter(tags=["Projections & Reference"])


def _compute_etag(content: dict[str, Any]) -> str:
    """Computes an ETag from JSON content."""
    serialized = json.dumps(content, sort_keys=True).encode("utf-8")
    digest = hashlib.sha256(serialized).hexdigest()[:16]
    return f'"{digest}"'


@router.get("/projections/{gw}")
def get_projection_bundle(
    gw: int,
    if_none_match: str | None = Header(default=None, alias="If-None-Match"),
    db: Session = Depends(get_db),
) -> Response:
    """
    Returns the published projection bundle for gameweek `gw`.
    Served directly from published_projections table without recomputing.
    Supports ETag and 304 Not Modified.
    """
    logger.info("Fetching published projection bundle for GW %d", gw)
    pub = db.query(PublishedProjection).filter(PublishedProjection.gameweek == gw).first()
    if not pub:
        logger.warning("No published projections found for GW %d", gw)
        raise AppError(
            code="PROJECTIONS_UNAVAILABLE",
            message=f"Projections for gameweek {gw} are not yet published",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    bundle = cast(dict[str, Any], pub.bundle_json)
    etag = _compute_etag(bundle)

    # Check ETag match
    if if_none_match:
        # Strip weak validator prefix if present
        client_etags = [t.strip().strip("W/") for t in if_none_match.split(",")]
        cleaned_etag = etag.strip("W/")
        if cleaned_etag in client_etags or "*" in client_etags:
            return Response(
                status_code=status.HTTP_304_NOT_MODIFIED,
                headers={
                    "ETag": etag,
                    "Cache-Control": "public, max-age=300",
                },
            )

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=bundle,
        headers={
            "ETag": etag,
            "Cache-Control": "public, max-age=300",
        },
    )


@router.get("/projections/{gw}/players/{fpl_id}")
def get_player_projection(
    gw: int,
    fpl_id: int,
    db: Session = Depends(get_db),
) -> JSONResponse:
    """
    Returns projection details for a specific player in gameweek `gw`.
    Includes player metadata, upcoming fixtures, opponent context, and deterministic attributions.
    """
    player = db.query(Player).filter(Player.fpl_id == fpl_id).first()
    pub = db.query(PublishedProjection).filter(PublishedProjection.gameweek == gw).first()

    if not player and not pub:
        raise AppError(
            code="NOT_FOUND",
            message=f"Player {fpl_id} not found",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    team = (
        db.query(Team).filter(Team.fpl_id == player.team_fpl_id).first()
        if player and player.team_fpl_id
        else None
    )

    player_info = (
        {
            "fpl_id": player.fpl_id,
            "web_name": player.web_name,
            "first_name": player.first_name,
            "second_name": player.second_name,
            "position": player.position,
            "team_fpl_id": player.team_fpl_id,
            "team_short_name": team.short_name if team else None,
            "now_cost": player.now_cost,
            "status": player.status,
            "chance_of_playing_next_round": player.chance_of_playing_next_round,
            "news": player.news,
        }
        if player
        else None
    )

    if not pub:
        if not player:
            raise AppError(
                code="NOT_FOUND",
                message=f"Player {fpl_id} not found",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "gameweek": gw,
                "fpl_id": fpl_id,
                "player": player_info,
                "model_version": None,
                "inputs_as_of": None,
                "fixtures": [],
                "attributions": [],
            },
            headers={"Cache-Control": "public, max-age=60"},
        )

    bundle = cast(dict[str, Any], pub.bundle_json)
    players = bundle.get("players", [])
    player_data = next((p for p in players if p.get("fpl_id") == fpl_id), None)

    if not player_data:
        raise AppError(
            code="NOT_FOUND",
            message=f"Player {fpl_id} not found in GW {gw} projections",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    fixtures = player_data.get("fixtures", []) if player_data else []

    # Enrich fixture context with opponent information
    enriched_fixtures: list[dict[str, Any]] = []
    for f in fixtures:
        f_dict = dict(f)
        fixture_db = db.query(Fixture).filter(Fixture.fpl_id == f.get("fixture_fpl_id")).first()
        if fixture_db and player and player.team_fpl_id:
            is_home = fixture_db.home_team_fpl_id == player.team_fpl_id
            opp_id = fixture_db.away_team_fpl_id if is_home else fixture_db.home_team_fpl_id
            opp_team = db.query(Team).filter(Team.fpl_id == opp_id).first()
            f_dict["is_home"] = is_home
            f_dict["opponent_short_name"] = opp_team.short_name if opp_team else None
            f_dict["kickoff_time"] = (
                fixture_db.kickoff_time.isoformat() if fixture_db.kickoff_time else None
            )
            if opp_team:
                f_dict["opponent_attack_strength"] = (
                    opp_team.strength_attack_away if is_home else opp_team.strength_attack_home
                )
                f_dict["opponent_defence_strength"] = (
                    opp_team.strength_defence_away if is_home else opp_team.strength_defence_home
                )
        enriched_fixtures.append(f_dict)

    # Generate attributions from primary fixture projection
    attributions = AttributionEngine.generate_attributions(fixtures[0]) if fixtures else []

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "gameweek": gw,
            "fpl_id": fpl_id,
            "player": player_info,
            "model_version": bundle.get("model_version"),
            "inputs_as_of": bundle.get("inputs_as_of"),
            "fixtures": enriched_fixtures,
            "attributions": attributions,
        },
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/gameweeks/current")
async def get_current_gameweek(db: Session = Depends(get_db)) -> JSONResponse:
    """
    Returns current and next gameweek metadata, advancing from stale DB flags
    using wall-clock time and opportunistically refreshing bootstrap data
    (respecting the 10-minute upstream throttle) when the DB is behind.
    """
    current_gw = db.query(Gameweek).filter(Gameweek.is_current.is_(True)).first()
    next_gw = db.query(Gameweek).filter(Gameweek.is_next.is_(True)).first()

    now = datetime.now(UTC)
    db_stale = (
        not next_gw
        or not current_gw
        or (next_gw.deadline_time is not None and next_gw.deadline_time < now)
    )
    if db_stale:
        last_bs = fpl_client.last_bootstrap_time
        throttle = fpl_client.bootstrap_throttle_seconds
        if last_bs is None or (time.monotonic() - last_bs) >= throttle:
            try:
                await run_bootstrap_job(db)
                current_gw = db.query(Gameweek).filter(Gameweek.is_current.is_(True)).first()
                next_gw = db.query(Gameweek).filter(Gameweek.is_next.is_(True)).first()
            except (UpstreamUnavailableError, SQLAlchemyError, RuntimeError, ValueError) as exc:
                logger.warning("Opportunistic bootstrap refresh in /gameweeks/current failed: %s", exc)

    if not next_gw or (next_gw.deadline_time and next_gw.deadline_time < now):
        # Advance to earliest upcoming gameweek based on wall-clock deadline
        upcoming = (
            db.query(Gameweek)
            .filter(Gameweek.deadline_time > now)
            .order_by(Gameweek.deadline_time.asc())
            .first()
        )
        if upcoming is not None:
            next_gw = upcoming
        elif not next_gw:
            next_gw = (
                db.query(Gameweek)
                .filter(Gameweek.finished.is_(False))
                .order_by(Gameweek.id.asc())
                .first()
            )

    if not current_gw or (
        next_gw is not None
        and current_gw.id >= next_gw.id
        and next_gw.deadline_time
        and next_gw.deadline_time > now
    ) or (
        current_gw.deadline_time
        and next_gw is not None
        and next_gw.id > current_gw.id + 1
    ):
        # Advance current_gw to the most recent gameweek whose deadline has passed
        latest_started = (
            db.query(Gameweek)
            .filter(Gameweek.deadline_time <= now)
            .order_by(Gameweek.deadline_time.desc())
            .first()
        )
        if latest_started is not None:
            current_gw = latest_started
        elif not current_gw:
            current_gw = (
                db.query(Gameweek)
                .filter(Gameweek.finished.is_(True))
                .order_by(Gameweek.id.desc())
                .first()
            )

    def serialize_gw(gw: Gameweek | None) -> dict[str, Any] | None:
        if not gw:
            return None
        return {
            "id": gw.id,
            "name": gw.name,
            "deadline_time": gw.deadline_time.isoformat() if gw.deadline_time else None,
            "finished": gw.finished,
            "is_current": gw.is_current,
            "is_next": gw.is_next,
        }

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "current": serialize_gw(current_gw),
            "next": serialize_gw(next_gw),
        },
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/fixtures")
def get_fixtures(
    gw: int | None = Query(default=None, description="Gameweek filter"),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """
    Returns Premier League fixtures, optionally filtered by gameweek.
    """
    query = db.query(Fixture)
    if gw is not None:
        query = query.filter(Fixture.gameweek == gw)

    fixtures = query.order_by(Fixture.kickoff_time.asc().nulls_last()).all()
    teams_map = {t.fpl_id: t for t in db.query(Team).all()}

    payload = [
        {
            "fpl_id": f.fpl_id,
            "gameweek": f.gameweek,
            "kickoff_time": f.kickoff_time.isoformat() if f.kickoff_time else None,
            "home_team_fpl_id": f.home_team_fpl_id,
            "home_team_short_name": (
                teams_map[f.home_team_fpl_id].short_name
                if f.home_team_fpl_id in teams_map
                else f"T{f.home_team_fpl_id}"
            ),
            "home_team_name": (
                teams_map[f.home_team_fpl_id].name
                if f.home_team_fpl_id in teams_map
                else ""
            ),
            "away_team_fpl_id": f.away_team_fpl_id,
            "away_team_short_name": (
                teams_map[f.away_team_fpl_id].short_name
                if f.away_team_fpl_id in teams_map
                else f"T{f.away_team_fpl_id}"
            ),
            "away_team_name": (
                teams_map[f.away_team_fpl_id].name
                if f.away_team_fpl_id in teams_map
                else ""
            ),
            "finished": f.finished,
            "home_score": f.home_score,
            "away_score": f.away_score,
        }
        for f in fixtures
    ]

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=payload,
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/players/search")
def search_players(
    q: str = Query(default="", min_length=0, description="Player name search query"),
    limit: int = Query(default=10, ge=1, le=1000, description="Max results"),
    _: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """
    Name lookup used for screenshot resolution and manual squad entry per Backend Design Â§11.2.
    Requires authenticated user.
    """
    clean_q = q.strip()
    if clean_q:
        search_term = f"%{clean_q}%"
        stmt = (
            select(Player)
            .where(
                or_(
                    Player.web_name.ilike(search_term),
                    Player.first_name.ilike(search_term),
                    Player.second_name.ilike(search_term),
                )
            )
            .limit(limit)
        )
    else:
        stmt = select(Player).order_by(Player.now_cost.desc()).limit(limit)

    players = db.execute(stmt).scalars().all()

    payload = [
        {
            "fpl_id": p.fpl_id,
            "web_name": p.web_name,
            "first_name": p.first_name,
            "second_name": p.second_name,
            "position": p.position,
            "team_fpl_id": p.team_fpl_id,
            "now_cost": p.now_cost,
            "status": p.status,
            "chance_of_playing_next_round": p.chance_of_playing_next_round,
        }
        for p in players
    ]

    return JSONResponse(status_code=status.HTTP_200_OK, content=payload)
