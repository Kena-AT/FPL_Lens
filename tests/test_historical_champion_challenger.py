"""
Historical Champion (v1.5) vs Challenger (Layer 1 v2) backtest on fpl_2023_24_real_history.json
per Engine Design §11.1, §11.2, §11.8 (4-GW block bootstrap).
"""

import json
from pathlib import Path

from fpl_lens.engine.layer1_v2.playing_time_v2 import calculate_playing_time_v2
from fpl_lens.engine.layer1_v2.validation_v2 import compare_champion_challenger
from fpl_lens.engine.playing_time import calculate_playing_time
from fpl_lens.engine.types import PlayerMatchHistory

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_historical_champion_vs_challenger_backtest():
    with open(FIXTURES_DIR / "fpl_2023_24_real_history.json", encoding="utf-8") as f:
        players = json.load(f)

    cohort = (
        [p for p in players if p["position"] == "GK"][:5]
        + [p for p in players if p["position"] == "DEF"][:15]
        + [p for p in players if p["position"] == "MID"][:15]
        + [p for p in players if p["position"] == "FWD"][:10]
    )

    gws: list[int] = []
    champ_preds: list[float] = []
    chall_preds: list[float] = []
    actuals: list[float] = []
    champ_p_start: list[float] = []
    chall_p_start: list[float] = []
    was_starter: list[bool] = []

    for gw in range(6, 26):
        for p in cohort:
            matches = p["matches"]
            prior_matches = [m for m in matches if m["gameweek"] < gw]
            target = next((m for m in matches if m["gameweek"] == gw), None)
            if not target or not prior_matches:
                continue

            hist = [
                PlayerMatchHistory(
                    gameweek=int(m["gameweek"]),
                    was_starter=bool(m["was_starter"]),
                    minutes=int(m["minutes"]),
                    total_points=int(m["total_points"]),
                )
                for m in prior_matches
            ]
            recent_mins = sum(h.minutes for h in hist[-3:])
            avail = 1.0 if recent_mins > 0 else 0.5
            pos = p["position"]

            pt_v1 = calculate_playing_time(avail, hist, position=pos)
            pt_v2 = calculate_playing_time_v2(
                availability=avail,
                history=hist,
                target_gameweek=gw,
                position=pos,
            )

            total_mins = sum(h.minutes for h in hist)
            avg_ppm = (sum(h.total_points for h in hist) / total_mins) if total_mins > 0 else 0.0
            champ_xp = pt_v1.expected_minutes * avg_ppm
            chall_xp = pt_v2.expected_minutes * avg_ppm

            gws.append(gw)
            champ_preds.append(champ_xp)
            chall_preds.append(chall_xp)
            actuals.append(float(target["total_points"]))
            champ_p_start.append(pt_v1.p_start)
            chall_p_start.append(pt_v2.p_start)
            was_starter.append(bool(target["was_starter"]))

    assert len(gws) > 400
    report = compare_champion_challenger(
        gws=gws,
        champion_preds=champ_preds,
        challenger_preds=chall_preds,
        actuals=actuals,
        champion_p_start=champ_p_start,
        challenger_p_start=chall_p_start,
        was_starter=was_starter,
    )
    print(
        f"\n[G-L1 Real 2023-24 Backtest N={len(gws)}] "
        f"champ_mae={report.champion_mae:.4f}, chall_mae={report.challenger_mae:.4f}, "
        f"mae_diff_ci={report.mae_improvement_ci}, "
        f"champ_brier={report.champion_brier_start:.4f}, "
        f"chall_brier={report.challenger_brier_start:.4f}, "
        f"chall_ece={report.challenger_ece_start:.4f}"
    )
    assert report.champion_mae > 0.0
    assert report.challenger_mae > 0.0
    assert report.challenger_brier_start <= report.champion_brier_start + 0.02
