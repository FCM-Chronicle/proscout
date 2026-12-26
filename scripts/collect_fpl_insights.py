"""olbauday/FPL-Core-Insights 공개 GitHub 저장소에서 2026/27 EPL 세부 매치 스탯을 수집·집계한다.

수집 지표 (전부 실제 2026/27 시즌 경기별 집계):
  - 공격/기대값: xG, xA, xGOT, 슈팅, 유효슈팅, 빅찬스 미스, 기회 창출, 박스 내 터치
  - 패스/진행: 성공 패스, 패스 성공률(%), 파이널 서드 패스, 크로스, 롱패스, 터치, 드리블 성공/성공률(%)
  - 수비/경합: 태클, 태클 성공, 인터셉트, 리커버리, 블록, 걷어내기, 공중볼/지상/총 경합 승리 및 승률(%), 드리블 허용
  - 골키퍼: 선방, 박스 내 선방, xGOT 허용, 실점 방지(goals_prevented), 스위퍼 액션, 하이 클레임
  - 피지컬: 최고 속도(top_speed), 뛴 거리(distance_covered), 스프린트 거리/횟수

출력:
  - data/raw_fpl_insights.json ({meta, players})
  - data/raw_fpl_insights.csv  (UTF-8-SIG)

실행 예시:
  python scripts/collect_fpl_insights.py --season 2026-2027 --refresh
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import requests

BASE_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = BASE_DIR / "raw"
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"

GITHUB_BASE = "https://raw.githubusercontent.com/olbauday/FPL-Core-Insights/main/data"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; BecomeAScout/1.0)",
    "Accept": "text/plain, */*",
}

LOGGER = logging.getLogger("scout.fpl_insights")

SUM_COLS = [
    "minutes_played",
    "goals",
    "assists",
    "total_shots",
    "shots_on_target",
    "xg",
    "xa",
    "xgot",
    "big_chances_missed",
    "chances_created",
    "touches",
    "touches_opposition_box",
    "successful_dribbles",
    "dispossessed",
    "accurate_passes",
    "final_third_passes",
    "accurate_crosses",
    "accurate_long_balls",
    "tackles",
    "tackles_won",
    "interceptions",
    "recoveries",
    "blocks",
    "clearances",
    "headed_clearances",
    "dribbled_past",
    "duels_won",
    "duels_lost",
    "ground_duels_won",
    "aerial_duels_won",
    "was_fouled",
    "fouls_committed",
    "defensive_contributions",
    "saves",
    "saves_inside_box",
    "goals_conceded",
    "xgot_faced",
    "goals_prevented",
    "sweeper_actions",
    "high_claim",
    "gk_accurate_passes",
    "gk_accurate_long_balls",
    "penalties_scored",
    "penalties_missed",
    "distance_covered",
    "sprinting_distance",
    "number_of_sprints",
]

PCT_COLS = [
    "accurate_passes_percent",
    "successful_dribbles_percent",
    "tackles_won_percent",
    "ground_duels_won_percent",
    "aerial_duels_won_percent",
    "accurate_crosses_percent",
    "accurate_long_balls_percent",
]


def setup_logging() -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    LOGGER.setLevel(logging.INFO)
    LOGGER.handlers.clear()
    fmt = logging.Formatter("[%(asctime)s] %(levelname)s | %(message)s", "%H:%M:%S")
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    LOGGER.addHandler(sh)


def fetch_csv_cached(
    session: requests.Session,
    url: str,
    cache_path: Path,
    *,
    refresh: bool = False,
    allow_missing: bool = False,
) -> pd.DataFrame | None:
    if not refresh and cache_path.exists() and cache_path.stat().st_size > 0:
        try:
            return pd.read_csv(cache_path, encoding="utf-8")
        except Exception:
            pass

    for attempt in range(1, 4):
        try:
            r = session.get(url, headers=HEADERS, timeout=25)
            if r.status_code == 200 and r.text.strip():
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(r.text, encoding="utf-8")
                return pd.read_csv(io.StringIO(r.text))
            if r.status_code == 404 and allow_missing:
                return None
            LOGGER.warning("HTTP %d (%s, 시도 %d/3)", r.status_code, url, attempt)
        except requests.RequestException as exc:
            LOGGER.warning("요청 오류 (%s, 시도 %d/3): %s", url, attempt, exc)
        time.sleep(1.5 * attempt)
    return None


def _weighted_pct(series: pd.Series, weights: pd.Series) -> float | None:
    mask = series.notna() & weights.notna() & (weights > 0)
    if not mask.any():
        return None
    w = weights[mask]
    v = series[mask]
    return round(float((v * w).sum() / w.sum()), 2)


def _num_or_none(val: Any, decimals: int = 3) -> float | int | None:
    if pd.isna(val):
        return None
    f = float(val)
    if abs(f - round(f)) < 1e-9:
        return int(round(f))
    return round(f, decimals)


def main() -> int:
    setup_logging()
    parser = argparse.ArgumentParser(description="FPL-Core-Insights 2026/27 EPL 세부 스탯 수집기")
    parser.add_argument("--season", default="2026-2027", help="GitHub 저장소 시즌 폴더명 (기본: 2026-2027)")
    parser.add_argument("--max-gw", type=int, default=38)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()

    season_gh = args.season
    cache_dir = RAW_DIR / "2026-27" / "EPL" / "fpl_insights"
    session = requests.Session()

    base = f"{GITHUB_BASE}/{season_gh}"
    players_df = fetch_csv_cached(session, f"{base}/players.csv", cache_dir / "players.csv", refresh=args.refresh)
    teams_df = fetch_csv_cached(session, f"{base}/teams.csv", cache_dir / "teams.csv", refresh=args.refresh)
    if players_df is None or teams_df is None:
        LOGGER.error("players.csv 또는 teams.csv 조회 실패")
        return 1

    # 팀 코드 -> 팀 이름
    team_map = dict(zip(teams_df["code"], teams_df["name"]))

    # player_id -> 메타 정보
    meta_map: dict[int, dict[str, Any]] = {}
    for _, row in players_df.iterrows():
        pid = int(row["player_id"])
        first = str(row.get("first_name", "")).strip()
        second = str(row.get("second_name", "")).strip()
        web = str(row.get("web_name", "")).strip()
        full_name = " ".join(p for p in (first, second) if p and p != "nan").strip() or web
        team_name = str(team_map.get(row.get("team_code"), "")).strip()
        meta_map[pid] = {
            "name": full_name,
            "short_name": web,
            "team": team_name,
            "position": str(row.get("position", "")).strip(),
        }

    # GW1..GW38 playermatchstats.csv 수집
    frames: list[pd.DataFrame] = []
    loaded_gws: list[int] = []
    for gw in range(1, args.max_gw + 1):
        url = f"{base}/By%20Tournament/Premier%20League/GW{gw}/playermatchstats.csv"
        df = fetch_csv_cached(
            session,
            url,
            cache_dir / f"gw{gw:02d}_playermatchstats.csv",
            refresh=args.refresh,
            allow_missing=True,
        )
        if df is None or df.empty:
            continue
        df["gw"] = gw
        frames.append(df)
        loaded_gws.append(gw)
        LOGGER.info("GW%d 로드: %d행", gw, len(df))

    if not frames:
        LOGGER.error("수집된 playermatchstats.csv가 없습니다.")
        return 1

    all_df = pd.concat(frames, ignore_index=True)
    # 중복 매치 제거 및 실제 출전(>0분) 경기만 집계
    if "match_id" in all_df.columns:
        all_df = all_df.sort_values("gw").drop_duplicates(subset=["player_id", "match_id"], keep="last")

    # 수치 변환
    numeric_cols = [c for c in SUM_COLS + PCT_COLS + ["top_speed"] if c in all_df.columns]
    for c in numeric_cols:
        all_df[c] = pd.to_numeric(all_df[c], errors="coerce")

    played_df = all_df[all_df["minutes_played"].fillna(0) > 0].copy()
    LOGGER.info(
        "총 GW %d개 (%d~%d) | 고유 출전 기록 %d건 | 고유 선수 %d명",
        len(loaded_gws),
        min(loaded_gws),
        max(loaded_gws),
        len(played_df),
        played_df["player_id"].nunique(),
    )

    # 선수별 시즌 집계
    players_out: list[dict[str, Any]] = []
    for pid_raw, grp in played_df.groupby("player_id"):
        pid = int(pid_raw)
        info = meta_map.get(pid, {"name": f"Player {pid}", "short_name": "", "team": "", "position": ""})
        minutes = float(grp["minutes_played"].fillna(0).sum())
        apps = int(len(grp))

        rec: dict[str, Any] = {
            "source": "fpl_insights",
            "source_id": str(pid),
            "league": "EPL",
            "name": info["name"],
            "short_name": info["short_name"],
            "team": info["team"],
            "position": info["position"],
            "appearances": apps,
            "minutes": int(round(minutes)),
        }

        for c in SUM_COLS:
            if c == "minutes_played" or c not in grp.columns:
                continue
            if grp[c].notna().any():
                rec[c] = _num_or_none(grp[c].sum(min_count=1))

        for c in PCT_COLS:
            if c not in grp.columns:
                continue
            w = grp["minutes_played"]
            rec[c] = _weighted_pct(grp[c], w)

        if "top_speed" in grp.columns and grp["top_speed"].notna().any():
            rec["top_speed"] = round(float(grp["top_speed"].max()), 2)

        # 파생 고급 지표
        if rec.get("goals") is not None and rec.get("xg") is not None:
            rec["goals_minus_xg"] = round(float(rec["goals"]) - float(rec["xg"]), 3)
        if rec.get("assists") is not None and rec.get("xa") is not None:
            rec["assists_minus_xa"] = round(float(rec["assists"]) - float(rec["xa"]), 3)
        if rec.get("duels_won") is not None and rec.get("duels_lost") is not None:
            tot_d = float(rec["duels_won"]) + float(rec["duels_lost"])
            if tot_d > 0:
                rec["duels_won_percent"] = round((float(rec["duels_won"]) / tot_d) * 100.0, 2)
        if rec.get("accurate_passes") is not None and rec.get("final_third_passes") is not None:
            ap = float(rec["accurate_passes"])
            if ap > 0:
                rec["final_third_pass_share"] = round((float(rec["final_third_passes"]) / ap) * 100.0, 2)
        if rec.get("distance_covered") is not None and apps > 0:
            rec["distance_per_match_km"] = round((float(rec["distance_covered"]) / apps) / 1000.0, 2)

        players_out.append(rec)

    players_out.sort(key=lambda x: x.get("minutes", 0), reverse=True)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    json_path = DATA_DIR / "raw_fpl_insights.json"
    csv_path = DATA_DIR / "raw_fpl_insights.csv"

    payload = {
        "meta": {
            "source": "fpl_insights",
            "attribution": "olbauday/FPL-Core-Insights (GitHub)",
            "league": "EPL",
            "season": "2026/27",
            "gameweeks": loaded_gws,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "count": len(players_out),
        },
        "players": players_out,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    pd.DataFrame(players_out).to_csv(csv_path, index=False, encoding="utf-8-sig")

    LOGGER.info("저장 완료: %s (%d명)", json_path.relative_to(BASE_DIR), len(players_out))
    LOGGER.info("저장 완료: %s (%d행)", csv_path.relative_to(BASE_DIR), len(players_out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
