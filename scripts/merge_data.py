"""수집된 다중 출처 선수 데이터를 통합·정규화하는 파이프라인.

기능:
  1. unidecode + 소문자화 + 특수문자 제거 기반 선수명/팀명 정규화
  2. TEAM_NAME_MAP + 출생연도(또는 나이) + rapidfuzz 유사도 매칭
  3. data/manual_map.json 수동 매핑 보정 우선 적용
  4. 매칭 실패·모호 케이스를 data/unmatched_report.json으로 상세 출력
  5. 출처 접두사(us_, ss_/fm_, tm_)로 지표 덮어쓰기 방지 및 Per 90 지표 자동 계산
  6. data/players_merged.json 및 data/players_merged.csv 저장
  7. --embed-html 옵션 시 index.html 내 <script id="embedded-data">에 직접 내장

실행 예시:
  python scripts/merge_data.py
  python scripts/merge_data.py --league EPL --season 2026 --embed-html
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from rapidfuzz import fuzz
from unidecode import unidecode

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import config  # noqa: E402

LOGGER = logging.getLogger("scout.merge")

# Per 90 계산 대상 누적 지표 (출처별)
PER90_METRICS: dict[str, tuple[str, list[str]]] = {
    "understat": (
        "us_minutes",
        [
            "us_goals",
            "us_xG",
            "us_assists",
            "us_xA",
            "us_shots",
            "us_key_passes",
            "us_npg",
            "us_npxG",
            "us_xGChain",
            "us_xGBuildup",
            "us_yellow_cards",
            "us_red_cards",
        ],
    ),
    "sofascore": (
        "ss_minutes",
        [
            "ss_goals",
            "ss_assists",
            "ss_expected_goals",
            "ss_expected_assists",
            "ss_total_shots",
            "ss_shots_on_target",
            "ss_key_passes",
            "ss_big_chances_created",
            "ss_big_chances_missed",
            "ss_accurate_passes",
            "ss_total_passes",
            "ss_accurate_final_third_passes",
            "ss_accurate_long_balls",
            "ss_accurate_crosses",
            "ss_successful_dribbles",
            "ss_total_contest",
            "ss_tackles",
            "ss_interceptions",
            "ss_clearances",
            "ss_blocked_shots",
            "ss_total_duels_won",
            "ss_aerial_duels_won",
            "ss_ground_duels_won",
            "ss_fouls",
            "ss_was_fouled",
            "ss_possession_lost",
            "ss_saves",
            "ss_goals_conceded",
        ],
    ),
    "fotmob": (
        "fm_minutes",
        [
            "fm_goals",
            "fm_goal_assist",
            "fm_expected_goals",
            "fm_expected_assists",
            "fm_total_scoring_att",
            "fm_ontarget_scoring_att",
            "fm_big_chance_created",
            "fm_total_att_assist",
            "fm_accurate_pass",
            "fm_accurate_long_balls",
            "fm_passes_into_final_third",
            "fm_won_contest",
            "fm_won_tackle",
            "fm_interception",
            "fm_effective_clearance",
            "fm_duel_won",
            "fm_aerial_won",
            "fm_ground_duel_won",
            "fm_fouls",
            "fm_was_fouled",
            "fm_saves",
        ],
    ),
    "fpl_insights": (
        "fi_minutes",
        [
            "fi_goals",
            "fi_assists",
            "fi_total_shots",
            "fi_shots_on_target",
            "fi_xg",
            "fi_xa",
            "fi_xgot",
            "fi_big_chances_missed",
            "fi_chances_created",
            "fi_touches",
            "fi_touches_opposition_box",
            "fi_successful_dribbles",
            "fi_dispossessed",
            "fi_accurate_passes",
            "fi_final_third_passes",
            "fi_accurate_crosses",
            "fi_accurate_long_balls",
            "fi_tackles",
            "fi_tackles_won",
            "fi_interceptions",
            "fi_recoveries",
            "fi_blocks",
            "fi_clearances",
            "fi_headed_clearances",
            "fi_dribbled_past",
            "fi_duels_won",
            "fi_duels_lost",
            "fi_ground_duels_won",
            "fi_aerial_duels_won",
            "fi_was_fouled",
            "fi_fouls_committed",
            "fi_defensive_contributions",
            "fi_saves",
            "fi_saves_inside_box",
            "fi_goals_conceded",
            "fi_xgot_faced",
            "fi_goals_prevented",
            "fi_sweeper_actions",
            "fi_high_claim",
            "fi_distance_covered",
            "fi_sprinting_distance",
            "fi_number_of_sprints",
        ],
    ),
    "transfermarkt": (
        "tm_minutes",
        [
            "tm_goals",
            "tm_npg",
            "tm_assists",
            "tm_ga_points",
            "tm_penalties",
            "tm_yellow_cards",
            "tm_red_cards",
            "tm_clean_sheets",
            "tm_goals_conceded",
        ],
    ),
    "pitchapi": (
        "pa_minutes",
        [
            "pa_actions",
            "pa_shots",
            "pa_shots_on_target",
            "pa_xg",
            "pa_xgot",
            "pa_carrying_carries",
            "pa_carrying_carry_distance",
            "pa_carrying_progressive_carries",
            "pa_carrying_progressive_carry_distance",
            "pa_carrying_carries_into_final_third",
            "pa_carrying_carries_into_box",
            "pa_carrying_take_ons",
            "pa_carrying_take_ons_won",
            "pa_carrying_miscontrols",
            "pa_carrying_dispossessed",
            "pa_creation_sca",
            "pa_creation_gca",
            "pa_creation_second_assists",
            "pa_creation_chances_created",
            "pa_creation_xag",
            "pa_creation_xg_chain",
            "pa_creation_xg_buildup",
            "pa_defending_tackles",
            "pa_defending_interceptions",
            "pa_defending_blocks",
            "pa_defending_clearances",
            "pa_defending_aerials",
            "pa_defending_aerials_won",
            "pa_defending_recoveries",
            "pa_defending_dribbled_past",
            "pa_goalkeeping_saves",
            "pa_goalkeeping_goals_conceded",
            "pa_passing_key_passes",
            "pa_passing_assists",
            "pa_passing_through_balls",
            "pa_passing_crosses",
            "pa_passing_switches",
            "pa_passing_passes",
            "pa_passing_progressive_passes",
            "pa_passing_passes_into_box",
            "pa_possession_value_xt_total",
            "pa_possession_value_vaep_total",
            "pa_possession_value_vaep_offensive",
            "pa_possession_value_vaep_defensive",
        ],
    ),
}

CANONICAL_METRICS: dict[str, tuple[str, ...]] = {
    "xg": ("pa_xg", "fi_xg", "us_xG", "ss_expected_goals", "fm_expected_goals"),
    "xa": ("fi_xa", "us_xA", "ss_expected_assists", "fm_expected_assists"),
    "goals": ("fi_goals", "tm_goals", "us_goals", "ss_goals", "fm_goals"),
    "assists": ("pa_passing_assists", "fi_assists", "tm_assists", "us_assists", "ss_assists", "fm_goal_assist"),
    "shots": ("pa_shots", "fi_total_shots", "us_shots", "ss_total_shots", "fm_total_scoring_att"),
    "key_passes": ("pa_passing_key_passes", "fi_chances_created", "us_key_passes", "ss_key_passes", "fm_total_att_assist"),
    "tackles": ("pa_defending_tackles", "fi_tackles", "ss_tackles", "fm_won_tackle"),
    "interceptions": ("pa_defending_interceptions", "fi_interceptions", "ss_interceptions", "fm_interception"),
    "clearances": ("pa_defending_clearances", "fi_clearances", "ss_clearances", "fm_effective_clearance"),
    "successful_dribbles": ("pa_carrying_take_ons_won", "fi_successful_dribbles", "ss_successful_dribbles", "fm_won_contest"),
    "pass_accuracy": ("pa_passing_pass_accuracy", "fi_accurate_passes_percent", "ss_accurate_passes_percentage", "fm_accurate_pass_percent"),
    "final_third_passes": ("fi_final_third_passes", "ss_accurate_final_third_passes", "fm_passes_into_final_third"),
    "duels_won": ("pa_defending_duels_won", "fi_duels_won", "ss_total_duels_won", "fm_duel_won"),
    "aerial_duels_won": ("pa_defending_aerials_won", "fi_aerial_duels_won", "ss_aerial_duels_won", "fm_aerial_won"),
    "xg_chain": ("pa_creation_xg_chain", "us_xGChain"),
}
SOURCE_LABELS = {
    "pa": "PitchAPI",
    "fi": "FPL Insights",
    "tm": "Transfermarkt",
    "us": "Understat",
    "ss": "Sofascore",
    "fm": "FotMob",
}
SOURCE_MINUTES = {
    "pa": "pa_minutes",
    "fi": "fi_minutes",
    "tm": "tm_minutes",
    "us": "us_minutes",
    "ss": "ss_minutes",
    "fm": "fm_minutes",
}


# ---------------------------------------------------------------------------
# 로깅 & 문자열 정규화
# ---------------------------------------------------------------------------
def setup_logging() -> None:
    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    LOGGER.setLevel(logging.INFO)
    LOGGER.handlers.clear()
    fmt = logging.Formatter("[%(asctime)s] %(levelname)s | %(message)s", "%Y-%m-%d %H:%M:%S")
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    LOGGER.addHandler(sh)
    fh = logging.FileHandler(config.LOG_FILE_PATH, encoding="utf-8")
    fh.setFormatter(fmt)
    LOGGER.addHandler(fh)


def normalize_text(text: str | None) -> str:
    """unidecode + 소문자화 + 특수문자/다중공백 제거."""
    if not text:
        return ""
    s = unidecode(str(text)).lower()
    s = s.replace("-", " ").replace("'", "").replace("`", "")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def normalize_team(team: str | None) -> str:
    """TEAM_NAME_MAP을 적용한 정규화 팀명."""
    raw = normalize_text(team)
    if not raw:
        return ""
    if raw in config.TEAM_NAME_MAP:
        return config.TEAM_NAME_MAP[raw]
    # 접미사 fc/afc 제거 후 재조회
    stripped = re.sub(r"\b(fc|afc|cf|sc|ac|ssc)\b", "", raw)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    return config.TEAM_NAME_MAP.get(stripped, stripped or raw)


def normalize_position_group(pos: str | None) -> str:
    """다양한 출처의 포지션 문자열을 GK / DF / MF / FW로 통일."""
    if not pos:
        return "UNK"
    p = normalize_text(pos)
    if any(k in p for k in ("goalkeeper", "keeper")) or p == "g" or p == "gk":
        return "GK"
    if any(k in p for k in ("back", "defender", "defence")) or p in ("d", "df", "cb", "lb", "rb", "lwb", "rwb"):
        return "DF"
    if "midfield" in p:
        return "MF"
    if p in ("m", "mf", "dm", "cm", "am", "cdm", "cam", "lm", "rm"):
        return "MF"
    if any(k in p for k in ("forward", "striker", "centre forward", "attack", "winger")) or p in (
        "f",
        "fw",
        "st",
        "lw",
        "rw",
        "ss",
        "cf",
    ):
        return "FW"
    # Understat 복합 표기 (예: 'F M S', 'D S', 'M S')
    tokens = p.split()
    if tokens:
        head = tokens[0]
        if head == "gk":
            return "GK"
        if head == "d":
            return "DF"
        if head == "m":
            return "MF"
        if head == "f":
            return "FW"
    return "UNK"


def _source_prefix(source: str) -> str:
    return {
        "understat": "us",
        "sofascore": "ss",
        "fotmob": "fm",
        "fpl_insights": "fi",
        "pitchapi": "pa",
        "transfermarkt": "tm",
    }.get(source, source[:2])


def _collapse_pitchapi_duplicates(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """같은 리그·정규화 이름·팀으로 중복된 PitchAPI ID를 한 선수 레코드로 합친다."""
    grouped: dict[tuple[str, ...], dict[str, Any]] = {}
    rate_totals: dict[tuple[str, ...], dict[str, list[float]]] = {}
    result: list[dict[str, Any]] = []
    rate_denominators = {"passing_pass_accuracy": "passing_passes"}

    for index, raw in enumerate(records):
        league = str(raw.get("league") or "").upper()
        name = normalize_text(raw.get("name"))
        team = normalize_team(raw.get("team"))
        key = (league, name, team) if league and name and team else (league, name, team, str(index))
        current = grouped.get(key)
        if current is None:
            current = dict(raw)
            grouped[key] = current
            result.append(current)
            for field_name, denominator_name in rate_denominators.items():
                value = raw.get(field_name)
                denominator = raw.get(denominator_name)
                if (
                    isinstance(value, (int, float))
                    and isinstance(denominator, (int, float))
                    and denominator > 0
                ):
                    totals = rate_totals.setdefault(key, {}).setdefault(field_name, [0.0, 0.0])
                    totals[0] += float(value) * float(denominator)
                    totals[1] += float(denominator)
            continue

        for field_name, value in raw.items():
            if field_name in {"source", "source_id", "name", "team", "league"} or value is None:
                continue
            if field_name in rate_denominators:
                denominator_name = rate_denominators[field_name]
                denominator = raw.get(denominator_name)
                if isinstance(value, (int, float)) and isinstance(denominator, (int, float)) and denominator > 0:
                    totals = rate_totals.setdefault(key, {}).setdefault(field_name, [0.0, 0.0])
                    totals[0] += float(value) * float(denominator)
                    totals[1] += float(denominator)
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                previous = current.get(field_name)
                current[field_name] = (previous if isinstance(previous, (int, float)) else 0) + value
            elif current.get(field_name) in (None, ""):
                current[field_name] = value

    for key, totals_by_field in rate_totals.items():
        current = grouped[key]
        for field_name, (weighted_total, denominator_total) in totals_by_field.items():
            if denominator_total > 0:
                current[field_name] = weighted_total / denominator_total

    return result


def load_json_safe(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        LOGGER.warning("JSON 로드 실패 (%s): %s", path, exc)
        return None


def load_manual_map(path: Path) -> tuple[dict[str, str], dict[str, str], set[str]]:
    """manual_map.json에서 (id 기반, key 기반, 무시 집합)을 로드."""
    by_id: dict[str, str] = {}
    by_key: dict[str, str] = {}
    ignore: set[str] = set()

    if not path.exists():
        template = {
            "_comment": "수동 선수 매칭 보정 파일. unmatched_report.json을 보고 필요한 항목만 추가하세요.",
            "overrides": {},
            "ignore": [],
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")
        return by_id, by_key, ignore

    data = load_json_safe(path)
    if not isinstance(data, dict):
        return by_id, by_key, ignore

    overrides = data.get("overrides") or {}
    for _, rule in overrides.items():
        if not isinstance(rule, dict):
            continue
        if rule.get("enabled", True) is False:
            continue
        src = str(rule.get("source", "")).strip().lower()
        target = str(rule.get("target_player_id", "")).strip()
        if not src or not target:
            continue
        src_id = str(rule.get("source_id", "")).strip()
        src_key = str(rule.get("source_key", "")).strip().lower()
        if src_id:
            by_id[f"{src}:{src_id}"] = target
        if src_key:
            by_key[f"{src}:{src_key}"] = target

    for item in data.get("ignore") or []:
        ignore.add(str(item).strip().lower())

    return by_id, by_key, ignore


# ---------------------------------------------------------------------------
# 유사도 매칭 점수 계산
# ---------------------------------------------------------------------------
def compute_match_score(candidate: dict[str, Any], base: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    """두 선수 레코드 간 매칭 점수와 세부 근거를 반환한다."""
    c_name = candidate["_norm_name"]
    b_name = base["_norm_name"]

    # 이름 유사도: 전체 정렬 유사도 + WRatio + 단일명/성씨 보너스
    tsr = fuzz.token_sort_ratio(c_name, b_name)
    wr = fuzz.WRatio(c_name, b_name)
    name_score = max(tsr, wr * 0.96)

    c_tokens = c_name.split()
    b_tokens = b_name.split()
    if c_tokens and b_tokens:
        # 'Rodri' vs 'Rodrigo Hernandez' 등 모노님/부분명 보정
        if len(c_tokens) == 1 and c_tokens[0] in b_tokens:
            name_score = max(name_score, 84.0)
        elif len(b_tokens) == 1 and b_tokens[0] in c_tokens:
            name_score = max(name_score, 84.0)
        # 성씨 완전 일치 + 이름 첫 글자 일치 (예: 'B. Fernandes' vs 'Bruno Fernandes')
        elif c_tokens[-1] == b_tokens[-1] and len(c_tokens[-1]) >= 4:
            if c_tokens[0][0] == b_tokens[0][0]:
                name_score = max(name_score, 90.0)
            else:
                name_score = max(name_score, 74.0)

    # 팀 일치 보너스 / 불일치 페널티
    c_team = candidate["_norm_team"]
    b_team = base["_norm_team"]
    team_match = False
    team_adj = 0.0
    if c_team and b_team:
        if c_team == b_team:
            team_match = True
            team_adj = 10.0
        elif fuzz.partial_ratio(c_team, b_team) >= 88:
            team_match = True
            team_adj = 8.0
        else:
            # 시즌 중 이적 가능성을 고려해 강한 배제 대신 페널티 부여
            team_adj = -14.0

    # 출생연도 / 나이 보정
    dob_adj = 0.0
    dob_diff: int | None = None
    c_by = candidate.get("_birth_year")
    b_by = base.get("_birth_year")
    if c_by and b_by:
        dob_diff = abs(int(c_by) - int(b_by))
        if dob_diff == 0:
            dob_adj = 6.0
        elif dob_diff <= config.MATCH_MAX_BIRTH_YEAR_DIFF:
            dob_adj = 2.0
        else:
            dob_adj = -28.0
    else:
        c_age = candidate.get("_age")
        b_age = base.get("_age")
        if c_age is not None and b_age is not None:
            age_diff = abs(int(c_age) - int(b_age))
            dob_diff = age_diff
            if age_diff == 0:
                dob_adj = 3.0
            elif age_diff == 1:
                dob_adj = 0.0
            else:
                dob_adj = -20.0

    total = max(0.0, min(115.0, name_score + team_adj + dob_adj))
    breakdown = {
        "name_score": round(name_score, 1),
        "team_match": team_match,
        "team_adj": team_adj,
        "dob_diff": dob_diff,
        "dob_adj": dob_adj,
        "total": round(total, 1),
    }
    return total, breakdown


def _enrich_record(rec: dict[str, Any], source: str) -> dict[str, Any]:
    """원본 레코드를 정규화하고 비접두사 필드를 출처 접두사(us_/ss_/fm_/tm_)로 매핑한다."""
    pfx = _source_prefix(source)
    out = dict(rec)

    # collect_data.py가 출력하는 비접두사 필드를 출처 접두사 필드로 보존
    identity_skip = {
        "source",
        "source_id",
        "name",
        "short_name",
        "team",
        "teams_all",
        "league",
        "nationality",
        "birth_year",
        "dob",
    }
    for k, v in list(rec.items()):
        if k.startswith("_") or k in identity_skip or k.startswith(f"{pfx}_"):
            continue
        if k == "secondary_positions" and isinstance(v, list):
            out[f"{pfx}_secondary_positions"] = ", ".join(str(x) for x in v if x)
        elif k == "main_position":
            out[f"{pfx}_position"] = v
            out["position"] = v
        elif k == "market_value_eur":
            out["tm_value_eur"] = v
        else:
            out[f"{pfx}_{k}"] = v

    # Understat 출전시간 별칭 호환
    if source == "understat":
        if "us_minutes" in out and "us_time" not in out:
            out["us_time"] = out["us_minutes"]
        elif "us_time" in out and "us_minutes" not in out:
            out["us_minutes"] = out["us_time"]

    # Transfermarkt 주 포지션 호환
    position = rec.get("position") or rec.get("main_position") or ""
    out["position"] = position
    out["_source"] = source
    out["_source_id"] = str(rec.get("source_id", rec.get(f"{pfx}_id", "")))
    out["_norm_name"] = normalize_text(rec.get("name"))
    out["_norm_team"] = normalize_team(rec.get("team"))
    out["_birth_year"] = rec.get("birth_year") or rec.get("tm_birth_year")
    out["_age"] = rec.get("age") if rec.get("age") is not None else rec.get("tm_age")
    out["_key"] = f"{out['_norm_name']}|{out['_norm_team']}"
    return out


def _merge_source_fields(base: dict[str, Any], incoming: dict[str, Any], source: str) -> None:
    """출처 접두사가 붙은 지표를 덮어쓰기 없이 결합하고 메타 정보를 보강한다."""
    pfx = _source_prefix(source)
    for k, v in incoming.items():
        if k.startswith("_") or k in ("source", "source_id"):
            continue
        if k.startswith(f"{pfx}_"):
            base[k] = v

    # 공통 메타 보강 (빈 값일 때만 채움)
    if not base.get("birth_year") and incoming.get("_birth_year"):
        base["birth_year"] = incoming["_birth_year"]
    if base.get("age") is None and incoming.get("_age") is not None:
        base["age"] = incoming["_age"]
    if not base.get("nationality") and incoming.get("nationality"):
        base["nationality"] = incoming["nationality"]
    if source == "transfermarkt" and incoming.get("position"):
        base["position"] = incoming["position"]
    elif not base.get("position") and incoming.get("position"):
        base["position"] = incoming["position"]

    if source not in base["match_sources"]:
        base["match_sources"].append(source)


def _create_base_player(rec: dict[str, Any], source: str) -> dict[str, Any]:
    pfx = _source_prefix(source)
    pid = f"{pfx}_{rec['_source_id'] or rec['_norm_name'].replace(' ', '_')}"
    base: dict[str, Any] = {
        "player_id": pid,
        "name": rec.get("name", ""),
        "team": rec.get("team", ""),
        "league": rec.get("league", ""),
        "position": rec.get("position", ""),
        "position_group": normalize_position_group(rec.get("position")),
        "age": rec.get("_age"),
        "birth_year": rec.get("_birth_year"),
        "nationality": rec.get("nationality", ""),
        "match_sources": [],
        "match_status": "single_source",
        "match_confidence": 100.0,
        "_norm_name": rec["_norm_name"],
        "_norm_team": rec["_norm_team"],
        "_birth_year": rec["_birth_year"],
        "_age": rec["_age"],
        "_aliases": [pid],
    }
    _merge_source_fields(base, rec, source)
    return base


# ---------------------------------------------------------------------------
# 병합 + Per 90 파생 계산
# ---------------------------------------------------------------------------
def compute_derived_metrics(players: list[dict[str, Any]]) -> None:
    """통합 출전시간(minutes), 포지션 그룹, 시장가치(백만 EUR), Per 90 지표 계산."""
    for p in players:
        # 출전 시간 우선순위: FI > PitchAPI > SS > FM > US > TM
        minutes = p.get("fi_minutes")
        if minutes is None or minutes <= 0:
            minutes = p.get("pa_minutes")
        if minutes is None or minutes <= 0:
            minutes = p.get("ss_minutes")
        if minutes is None or minutes <= 0:
            minutes = p.get("fm_minutes")
        if minutes is None or minutes <= 0:
            minutes = p.get("us_minutes") if p.get("us_minutes") is not None else p.get("us_time")
        if minutes is None or minutes <= 0:
            minutes = p.get("tm_minutes")
        p["minutes"] = int(round(minutes)) if minutes is not None else 0

        # 포지션 그룹 재정규화 (TM 세부 포지션이 있으면 더 정확)
        tm_pos = p.get("tm_position")
        if tm_pos:
            p["position"] = tm_pos
            p["position_group"] = normalize_position_group(tm_pos)
        elif p.get("position_group") in (None, "", "UNK"):
            p["position_group"] = normalize_position_group(p.get("position"))

        # 시장가치 백만 유로 파생
        val_eur = p.get("tm_value_eur")
        if isinstance(val_eur, (int, float)):
            p["tm_value_m_eur"] = round(val_eur / 1_000_000.0, 2)
        else:
            p["tm_value_m_eur"] = None

        # Per 90 지표 계산 (출처별 minutes 우선, 없으면 통합 minutes)
        for src, (min_col, metrics) in PER90_METRICS.items():
            if src not in p.get("match_sources", []):
                continue
            src_min = p.get(min_col)
            if src_min is None or src_min <= 0:
                src_min = p["minutes"]
            if not src_min or src_min <= 0:
                for m in metrics:
                    if m in p:
                        p[f"{m}_p90"] = None
                continue
            factor = 90.0 / float(src_min)
            for m in metrics:
                val = p.get(m)
                if isinstance(val, (int, float)):
                    p[f"{m}_p90"] = round(float(val) * factor, 3)

        for canonical, source_columns in CANONICAL_METRICS.items():
            for source_column in source_columns:
                value = p.get(source_column)
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    continue
                source_prefix = source_column.split("_", 1)[0]
                source_minutes = p.get(SOURCE_MINUTES.get(source_prefix, ""))
                if not isinstance(source_minutes, (int, float)) or source_minutes <= 0:
                    source_minutes = p["minutes"]
                p[canonical] = value
                p[f"{canonical}_source"] = SOURCE_LABELS.get(source_prefix, source_prefix)
                if source_minutes > 0 and canonical != "pass_accuracy":
                    p[f"{canonical}_p90"] = round(float(value) * 90.0 / float(source_minutes), 3)
                break

        # 소수점 깔끔하게 정리
        for k, v in list(p.items()):
            if isinstance(v, float) and not k.endswith("_p90") and k != "tm_value_m_eur":
                if abs(v) < 1000 and k not in ("tm_value_eur",):
                    p[k] = round(v, 3)


def merge_datasets(
    sources_data: dict[str, list[dict[str, Any]]],
    manual_map_path: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    by_id_map, by_key_map, ignore_set = load_manual_map(manual_map_path)
    if sources_data.get("pitchapi"):
        original_count = len(sources_data["pitchapi"])
        sources_data["pitchapi"] = _collapse_pitchapi_duplicates(sources_data["pitchapi"])
        collapsed_count = original_count - len(sources_data["pitchapi"])
        if collapsed_count:
            LOGGER.info("PitchAPI 중복 선수 통합: %d행 병합", collapsed_count)

    # 다중 리그 기준 데이터는 전체 리그를 포괄하는 Transfermarkt를 우선 사용한다.
    order = [
        s
        for s in ("transfermarkt", "pitchapi", "understat", "fpl_insights", "sofascore", "fotmob")
        if sources_data.get(s)
    ]
    if not order:
        return [], {"summary": {"total_issues": 0}, "unmatched": [], "ambiguous": []}

    anchor_src = order[0]
    LOGGER.info("기준(앵커) 출처: %s (%d명)", anchor_src, len(sources_data[anchor_src]))

    base_players: list[dict[str, Any]] = []
    base_by_id: dict[str, dict[str, Any]] = {}

    for raw in sources_data[anchor_src]:
        rec = _enrich_record(raw, anchor_src)
        if f"{anchor_src}:{rec['_source_id']}".lower() in ignore_set or rec["_key"] in ignore_set:
            continue
        base = _create_base_player(rec, anchor_src)
        base_players.append(base)
        base_by_id[base["player_id"]] = base

    unmatched_list: list[dict[str, Any]] = []
    ambiguous_list: list[dict[str, Any]] = []
    stats_counts: dict[str, dict[str, int]] = {}

    # 다중 리그 지원: 앵커 출처에 존재하는 리그 집합 (해당 리그 밖 선수는 매칭 없이 단일 출처로 추가)
    anchor_leagues = {str(b.get("league") or "").upper() for b in base_players if b.get("league")}
    anchor_identity_keys = {
        (
            str(base.get("league") or "").upper(),
            base.get("_norm_name", ""),
            base.get("_norm_team", ""),
        )
        for base in base_players
    }

    for src in order[1:]:
        records = sorted(
            sources_data[src],
            key=lambda raw: (
                str(raw.get("league") or "").upper(),
                normalize_text(raw.get("name")),
                normalize_team(raw.get("team")),
            )
            not in anchor_identity_keys,
        )
        c_manual = c_auto = c_ambig = c_unmatched = 0
        used_base_ids: set[str] = set()

        for raw in records:
            rec = _enrich_record(raw, src)
            id_lookup = f"{src}:{rec['_source_id']}"
            key_lookup = f"{src}:{rec['_key']}"

            if id_lookup.lower() in ignore_set or key_lookup.lower() in ignore_set:
                continue

            # 1) 수동 보정 매핑 최우선 적용
            target_id = by_id_map.get(id_lookup) or by_key_map.get(key_lookup)
            if target_id and target_id in base_by_id:
                target_base = base_by_id[target_id]
                _merge_source_fields(target_base, rec, src)
                target_base["match_status"] = "manual_matched"
                used_base_ids.add(target_id)
                c_manual += 1
                continue

            rec_league = str(rec.get("league") or "").upper()

            # 1-b) 앵커 출처에 없는 리그 선수 -> 매칭 대상이 없으므로 리포트 없이 단일 출처로 추가
            if anchor_leagues and rec_league and rec_league not in anchor_leagues:
                new_base = _create_base_player(rec, src)
                base_players.append(new_base)
                base_by_id[new_base["player_id"]] = new_base
                c_unmatched += 1
                continue

            # 2) 자동 유사도 매칭 (리그 정보가 양쪽 모두 있으면 같은 리그끼리만 비교)
            scored: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
            for base in base_players:
                if base["player_id"] in used_base_ids:
                    continue
                b_league = str(base.get("league") or "").upper()
                if rec_league and b_league and rec_league != b_league:
                    continue
                score, breakdown = compute_match_score(rec, base)
                if score >= config.MATCH_REVIEW_THRESHOLD:
                    scored.append((score, base, breakdown))

            scored.sort(key=lambda x: x[0], reverse=True)

            if not scored:
                # 매칭 실패 -> 새 단일 출처 선수로 보존하고 리포트에 기록
                new_base = _create_base_player(rec, src)
                base_players.append(new_base)
                base_by_id[new_base["player_id"]] = new_base
                c_unmatched += 1
                unmatched_list.append(
                    {
                        "source": src,
                        "source_id": rec["_source_id"],
                        "name": rec.get("name"),
                        "team": rec.get("team"),
                        "birth_year": rec.get("_birth_year"),
                        "age": rec.get("_age"),
                        "source_key": rec["_key"],
                        "reason": "no_candidate_above_review_threshold",
                        "top_candidates": [],
                        "manual_map_snippet": {
                            "enabled": True,
                            "source": src,
                            "source_id": rec["_source_id"],
                            "source_key": rec["_key"],
                            "target_player_id": "",
                            "note": f"{rec.get('name')} ({rec.get('team')})",
                        },
                    }
                )
                continue

            best_score, best_base, best_bd = scored[0]
            second_score = scored[1][0] if len(scored) > 1 else 0.0
            gap = best_score - second_score

            is_ambiguous = len(scored) > 1 and gap < config.MATCH_AMBIGUITY_MARGIN
            candidates_preview = [
                {
                    "target_player_id": b["player_id"],
                    "name": b["name"],
                    "team": b["team"],
                    "birth_year": b.get("birth_year"),
                    "score": bd,
                }
                for _, b, bd in scored[:3]
            ]

            if best_score >= config.MATCH_AUTO_THRESHOLD and not is_ambiguous:
                _merge_source_fields(best_base, rec, src)
                best_base["match_status"] = "matched"
                best_base["match_confidence"] = round(
                    min(float(best_base.get("match_confidence", 100.0)), min(100.0, best_score)),
                    1,
                )
                used_base_ids.add(best_base["player_id"])
                c_auto += 1
            elif best_score >= config.MATCH_AUTO_THRESHOLD and is_ambiguous:
                # 1위와 2위 점수 차가 작으면 자동 병합을 보류하고 모호 리포트에 기록
                new_base = _create_base_player(rec, src)
                new_base["match_status"] = "ambiguous"
                base_players.append(new_base)
                base_by_id[new_base["player_id"]] = new_base
                c_ambig += 1
                ambiguous_list.append(
                    {
                        "source": src,
                        "source_id": rec["_source_id"],
                        "name": rec.get("name"),
                        "team": rec.get("team"),
                        "birth_year": rec.get("_birth_year"),
                        "age": rec.get("_age"),
                        "source_key": rec["_key"],
                        "reason": f"ambiguous_top_gap_{gap:.1f}",
                        "top_candidates": candidates_preview,
                        "manual_map_snippet": {
                            "enabled": True,
                            "source": src,
                            "source_id": rec["_source_id"],
                            "source_key": rec["_key"],
                            "target_player_id": best_base["player_id"],
                            "note": f"검토 필요: {rec.get('name')} ({rec.get('team')})",
                        },
                    }
                )
            else:
                # review threshold 이상이지만 auto threshold 미만
                new_base = _create_base_player(rec, src)
                base_players.append(new_base)
                base_by_id[new_base["player_id"]] = new_base
                c_unmatched += 1
                unmatched_list.append(
                    {
                        "source": src,
                        "source_id": rec["_source_id"],
                        "name": rec.get("name"),
                        "team": rec.get("team"),
                        "birth_year": rec.get("_birth_year"),
                        "age": rec.get("_age"),
                        "source_key": rec["_key"],
                        "reason": f"low_confidence_{best_score:.1f}",
                        "top_candidates": candidates_preview,
                        "manual_map_snippet": {
                            "enabled": True,
                            "source": src,
                            "source_id": rec["_source_id"],
                            "source_key": rec["_key"],
                            "target_player_id": best_base["player_id"],
                            "note": f"확인 후 활성화: {rec.get('name')} ({rec.get('team')})",
                        },
                    }
                )

        stats_counts[src] = {
            "total": len(records),
            "manual_matched": c_manual,
            "auto_matched": c_auto,
            "ambiguous": c_ambig,
            "unmatched": c_unmatched,
        }
        LOGGER.info(
            "매칭 요약 [%s -> %s]: 전체 %d | 자동 %d | 수동 %d | 모호 %d | 미매칭 %d",
            src,
            anchor_src,
            len(records),
            c_auto,
            c_manual,
            c_ambig,
            c_unmatched,
        )

    compute_derived_metrics(base_players)

    # 내부 임시 키 제거 및 정렬 (출전 시간 내림차순)
    cleaned: list[dict[str, Any]] = []
    for p in base_players:
        row = {k: v for k, v in p.items() if not k.startswith("_")}
        if len(row.get("match_sources", [])) >= 2 and row.get("match_status") == "single_source":
            row["match_status"] = "matched"
        cleaned.append(row)

    cleaned.sort(key=lambda r: (r.get("minutes") or 0, r.get("tm_value_eur") or 0), reverse=True)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "anchor_source": anchor_src,
        "matching_stats": stats_counts,
        "summary": {
            "total_merged_players": len(cleaned),
            "multi_source_players": sum(1 for r in cleaned if len(r.get("match_sources", [])) >= 2),
            "ambiguous_count": len(ambiguous_list),
            "unmatched_count": len(unmatched_list),
        },
        "ambiguous": ambiguous_list,
        "unmatched": unmatched_list,
    }
    return cleaned, report


def _order_csv_columns(df: pd.DataFrame) -> pd.DataFrame:
    front = [
        "player_id",
        "name",
        "league",
        "team",
        "position_group",
        "position",
        "age",
        "birth_year",
        "nationality",
        "minutes",
        "tm_value_m_eur",
        "tm_value_eur",
        "match_status",
        "match_confidence",
        "match_sources",
    ]
    ordered = [c for c in front if c in df.columns]
    rest = sorted(c for c in df.columns if c not in ordered)
    return df[ordered + rest]


def embed_into_html(html_path: Path, payload: dict[str, Any]) -> bool:
    """index.html 내 <script id="embedded-data" type="application/json"> 내용을 교체한다."""
    if not html_path.exists():
        LOGGER.warning("HTML 파일 없음 (내장 건너뜀): %s", html_path)
        return False
    html = html_path.read_text(encoding="utf-8")
    pattern = re.compile(
        r'(<script\s+id="embedded-data"\s+type="application/json">)(.*?)(</script>)',
        re.DOTALL,
    )
    if not pattern.search(html):
        LOGGER.warning("index.html에서 embedded-data 스크립트 태그를 찾지 못함")
        return False
    # </script> 조기 종료 방지
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    new_html = pattern.sub(lambda m: f"{m.group(1)}{safe_json}{m.group(3)}", html, count=1)
    html_path.write_text(new_html, encoding="utf-8")
    LOGGER.info("HTML 데이터 내장 완료: %s", html_path.relative_to(config.BASE_DIR))
    return True


def _unwrap_source_rows(payload: Any) -> list[dict[str, Any]]:
    """{meta, players} 봉투 형식과 단순 list 형식을 모두 지원."""
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict) and isinstance(payload.get("players"), list):
        return [r for r in payload["players"] if isinstance(r, dict)]
    return []


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="다중 출처 선수 데이터 통합 및 정규화")
    parser.add_argument("--league", default=config.DEFAULT_LEAGUE, choices=list(config.LEAGUES.keys()))
    parser.add_argument("--season", default=config.DEFAULT_SEASON)
    parser.add_argument(
        "--embed-html",
        action="store_true",
        help="병합 결과를 index.html 내부에 직접 내장",
    )
    parser.add_argument(
        "--data-dir",
        default=str(config.DATA_DIR),
        help="collect_data.py가 저장한 data/raw_{source}.json 위치 (기본: data/)",
    )
    parser.add_argument(
        "--raw-dir",
        default=str(config.RAW_DIR),
        help="구형 raw/{source}_{league}_{season}.json 폴백 위치 (기본: raw/)",
    )
    return parser.parse_args()


def main() -> int:
    setup_logging()
    args = parse_args()

    league_key = args.league
    season = str(args.season)
    data_dir = Path(args.data_dir)
    raw_dir = Path(args.raw_dir)
    league_cfg = config.LEAGUES[league_key]

    sources_data: dict[str, list[dict[str, Any]]] = {}
    for src in ("understat", "fpl_insights", "pitchapi", "sofascore", "fotmob", "transfermarkt"):
        # 1순위: collect_data.py 출력 data/raw_{source}.json
        primary_path = data_dir / f"raw_{src}.json"
        fallback_path = raw_dir / f"{src}_{league_key}_{season}.json"
        chosen = primary_path if primary_path.exists() else fallback_path
        rows = _unwrap_source_rows(load_json_safe(chosen))
        if rows:
            sources_data[src] = rows
            LOGGER.info("로드 완료: %s (%d명)", chosen.name, len(rows))
        else:
            LOGGER.info("건너뜀 (파일 없음 또는 비어 있음): %s", primary_path.name)

    # 2) data/imports/*.csv 자동 감지 및 통합 (있으면 기존 raw_{source}.json에 병합/추가)
    imports_dir = data_dir / "imports"
    imports_dir.mkdir(parents=True, exist_ok=True)
    if any(imports_dir.glob("*.csv")):
        try:
            from scripts.import_csv import load_imports_dir

            imported = load_imports_dir(imports_dir)
            for src, csv_rows in imported.items():
                if not csv_rows:
                    continue
                if src not in sources_data:
                    sources_data[src] = csv_rows
                    LOGGER.info("CSV 자동 반영 [%s]: %d명 추가", src, len(csv_rows))
                else:
                    # 동일 선수(정규화 이름+팀)가 이미 있으면 빈 컬럼만 CSV로 보강, 없으면 추가
                    by_key = {
                        f"{normalize_text(r.get('name'))}|{normalize_team(r.get('team'))}": r
                        for r in sources_data[src]
                    }
                    added = updated = 0
                    for cr in csv_rows:
                        ck = f"{normalize_text(cr.get('name'))}|{normalize_team(cr.get('team'))}"
                        if ck in by_key:
                            for k, v in cr.items():
                                if k in ("source", "source_id"):
                                    continue
                                if v is not None and (by_key[ck].get(k) is None or by_key[ck].get(k) == ""):
                                    by_key[ck][k] = v
                            updated += 1
                        else:
                            sources_data[src].append(cr)
                            by_key[ck] = cr
                            added += 1
                    LOGGER.info("CSV 자동 반영 [%s]: 기존 보강 %d명, 신규 추가 %d명", src, updated, added)

                # 재사용 가능하도록 raw_{src}.json에도 저장
                raw_out = data_dir / f"raw_{src}.json"
                raw_out.write_text(
                    json.dumps(
                        {
                            "meta": {
                                "source": src,
                                "league": league_key,
                                "season": season,
                                "fetched_at": datetime.now(timezone.utc).isoformat(),
                                "includes_csv_imports": True,
                                "count": len(sources_data[src]),
                            },
                            "players": sources_data[src],
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
        except Exception as exc:
            LOGGER.warning("data/imports CSV 자동 처리 중 오류 (기존 데이터로 계속 진행): %s", exc)

    if not sources_data:
        LOGGER.error("통합할 원천 데이터가 없습니다. 먼저 scripts/collect_data.py를 실행하세요.")
        return 1

    merged_players, report = merge_datasets(sources_data, config.MANUAL_MAP_PATH)

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)

    season_display = f"{season}/{str(int(season) + 1)[-2:]}" if season.isdigit() else season

    # 실제 데이터에 포함된 리그 목록으로 메타 구성 (다중 리그면 MULTI)
    present_leagues = sorted({str(p.get("league") or "") for p in merged_players if p.get("league")})
    if len(present_leagues) > 1:
        meta_league = "MULTI"
        meta_league_name = " · ".join(
            config.LEAGUES.get(lk, {}).get("display_name", lk).split(" (")[0] for lk in present_leagues
        )
    else:
        meta_league = present_leagues[0] if present_leagues else league_key
        meta_league_name = config.LEAGUES.get(meta_league, league_cfg)["display_name"]

    payload = {
        "meta": {
            "league": meta_league,
            "leagues": present_leagues,
            "league_name": meta_league_name,
            "season": season_display,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "sources": list(sources_data.keys()),
            "player_count": len(merged_players),
            "multi_source_count": report["summary"]["multi_source_players"],
        },
        "players": merged_players,
    }

    config.MERGED_JSON_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    config.UNMATCHED_REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # CSV 저장 (UTF-8-SIG로 엑셀 한글/특수문자 호환)
    df = pd.DataFrame(merged_players)
    if "match_sources" in df.columns:
        df["match_sources"] = df["match_sources"].apply(
            lambda x: "|".join(x) if isinstance(x, list) else str(x)
        )
    df = _order_csv_columns(df)
    df.to_csv(config.MERGED_CSV_PATH, index=False, encoding="utf-8-sig")

    LOGGER.info("저장 완료: %s (%d명)", config.MERGED_JSON_PATH.relative_to(config.BASE_DIR), len(merged_players))
    LOGGER.info("저장 완료: %s (%d행 × %d열)", config.MERGED_CSV_PATH.relative_to(config.BASE_DIR), len(df), len(df.columns))
    LOGGER.info(
        "미매칭/모호 리포트: %s (모호 %d건, 미매칭 %d건)",
        config.UNMATCHED_REPORT_PATH.relative_to(config.BASE_DIR),
        report["summary"]["ambiguous_count"],
        report["summary"]["unmatched_count"],
    )

    if args.embed_html:
        embed_into_html(config.DASHBOARD_HTML_PATH, payload)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
