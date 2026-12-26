"""합법적으로 확보한 외부 선수 스탯 CSV 파일을 자동 감지·병합해 data/raw_{source}.json으로 변환.

기능:
  - 인코딩 자동 감지 (utf-8-sig, utf-8, cp949, euc-kr, latin-1) — 엑셀 저장 CSV 지원
  - 파일명 및 컬럼 헤더 기반 출처 자동 판별 (understat / sofascore / fotmob / transfermarkt)
  - 영문·한글·FBref/StatsBomb/Sofascore/FotMob/Understat 주요 컬럼 별칭 자동 매핑
  - 여러 CSV 파일(예: 슈팅.csv, 패스.csv, 수비.csv)을 선수(이름+팀) 기준으로 자동 가로 결합
  - FBref의 2단 헤더(상위 카테고리 행)도 자동 정리

단독 실행 예시:
  python scripts/import_csv.py
  python scripts/import_csv.py --input data/imports/epl_passing.csv --source sofascore
"""

from __future__ import annotations

import argparse
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from unidecode import unidecode

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
IMPORTS_DIR = DATA_DIR / "imports"

LOGGER = logging.getLogger("scout.import_csv")

# 자주 쓰이는 CSV 컬럼명 별칭 -> 내부 표준 키 자동 매핑
COLUMN_ALIASES: dict[str, list[str]] = {
    "name": ["name", "player", "player_name", "선수명", "선수", "이름"],
    "team": ["team", "club", "squad", "team_name", "소속팀", "팀", "구단"],
    "league": ["league", "comp", "competition", "리그"],
    "position": ["position", "pos", "포지션"],
    "age": ["age", "나이"],
    "birth_year": ["birth_year", "born", "출생연도", "생년"],
    "nationality": ["nationality", "nation", "country", "국적"],
    "minutes": ["minutes", "min", "mins", "minutes_played", "time", "playing_time_min", "출전시간", "출전분"],
    "appearances": ["appearances", "apps", "games", "mp", "matches", "playing_time_mp", "경기수", "경기"],
    "rating": ["rating", "avg_rating", "average_rating", "평점"],
    "goals": ["goals", "gls", "performance_gls", "골", "득점"],
    "npg": ["npg", "g_pk", "non_penalty_goals", "비pk골"],
    "assists": ["assists", "ast", "goal_assist", "performance_ast", "도움", "어시스트"],
    "xG": ["xg", "expected_goals", "expected_xg"],
    "npxG": ["npxg", "non_penalty_xg", "expected_npxg"],
    "xA": ["xa", "expected_assists", "xag", "expected_xag"],
    "xGChain": ["xgchain", "xg_chain"],
    "xGBuildup": ["xgbuildup", "xg_buildup"],
    "shots": ["shots", "sh", "total_shots", "total_scoring_att", "standard_sh", "슈팅"],
    "shots_on_target": ["shots_on_target", "sot", "ontarget_scoring_att", "유효슈팅"],
    "key_passes": ["key_passes", "kp", "total_att_assist", "키패스"],
    "big_chances_created": ["big_chances_created", "big_chance_created", "bcc", "빅찬스생성", "빅찬스"],
    "accurate_passes": ["accurate_passes", "accurate_pass", "passes_completed", "cmp", "total_cmp", "성공패스", "패스성공"],
    "total_passes": ["total_passes", "passes_attempted", "att", "total_att", "시도패스", "패스시도"],
    "accurate_passes_percentage": ["accurate_passes_percentage", "accurate_pass_percent", "pass_pct", "cmp_pct", "total_cmp_pct", "패스성공률"],
    "accurate_final_third_passes": [
        "accurate_final_third_passes",
        "passes_into_final_third",
        "final_third_passes",
        "prgp",
        "progressive_passes",
        "1_3",
        "전진패스",
        "파이널서드패스",
    ],
    "accurate_long_balls": ["accurate_long_balls", "long_cmp", "롱패스성공", "성공롱패스"],
    "accurate_crosses": ["accurate_crosses", "crs_pa", "크로스성공", "크로스"],
    "successful_dribbles": ["successful_dribbles", "won_contest", "dribbles_won", "succ_take_ons", "take_ons_succ", "드리블성공", "드리블"],
    "total_contest": ["total_contest", "dribbles_attempted", "take_ons_att", "드리블시도"],
    "successful_dribbles_percentage": ["successful_dribbles_percentage", "take_ons_succ_pct", "드리블성공률"],
    "tackles": ["tackles", "tkl", "won_tackle", "tackles_tkl", "태클"],
    "interceptions": ["interceptions", "int", "interception", "인터셉트"],
    "clearances": ["clearances", "clr", "effective_clearance", "걷어내기", "클리어링"],
    "blocked_shots": ["blocked_shots", "blocks_sh", "블록", "슛블록"],
    "total_duels_won": ["total_duels_won", "duel_won", "duels_won", "경합승리", "총경합승리"],
    "total_duels_won_percentage": ["total_duels_won_percentage", "duels_won_pct", "경합승률"],
    "aerial_duels_won": ["aerial_duels_won", "aerial_won", "aerials_won", "aerial_duels_won_count", "공중볼승리", "공중볼"],
    "aerial_duels_won_percentage": ["aerial_duels_won_percentage", "aerial_won_pct", "공중볼승률"],
    "ground_duels_won": ["ground_duels_won", "ground_duel_won", "지상경합승리", "지상경합"],
    "fouls": ["fouls", "fls", "파울"],
    "was_fouled": ["was_fouled", "fld", "피파울"],
    "yellow_cards": ["yellow_cards", "crdy", "yellow_card", "경고"],
    "red_cards": ["red_cards", "crdr", "red_card", "퇴장"],
    "saves": ["saves", "선방"],
    "clean_sheet": ["clean_sheet", "cs", "클린시트"],
    "market_value_eur": ["market_value_eur", "value_eur", "시장가치"],
}


def _norm_col(c: Any) -> str:
    return re.sub(r"[^a-z0-9가-힣]+", "_", str(c).strip().lower()).strip("_")


def _norm_key(text: Any) -> str:
    if not text:
        return ""
    s = unidecode(str(text)).lower()
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _clean_value(v: Any) -> Any:
    if pd.isna(v):
        return None
    if isinstance(v, (int, float)):
        return float(v) if isinstance(v, float) else int(v)
    s = str(v).strip()
    if s in ("", "-", "N/A", "n/a"):
        return None
    # Transfermarkt 표기 '€45.00m', '€850k' 지원
    low = s.lower()
    if low.startswith("€") and (low.endswith("m") or low.endswith("k")):
        mult = 1_000_000.0 if low.endswith("m") else 1_000.0
        num_s = re.sub(r"[^0-9.]", "", low.replace(",", "."))
        try:
            return float(num_s) * mult
        except ValueError:
            pass
    # '75.2%' / '1,800'
    cleaned = s.replace(",", "").replace("%", "").strip()
    try:
        num = float(cleaned)
        if num.is_integer() and "." not in cleaned:
            return int(num)
        return round(num, 4)
    except ValueError:
        return s


def read_csv_auto(csv_path: Path) -> pd.DataFrame:
    """인코딩 및 FBref식 2단 헤더를 자동 판별해 DataFrame으로 읽는다."""
    encodings = ("utf-8-sig", "utf-8", "cp949", "euc-kr", "latin-1")
    last_err: Exception | None = None
    for enc in encodings:
        try:
            df = pd.read_csv(csv_path, encoding=enc)
            break
        except Exception as exc:
            last_err = exc
    else:
        raise ValueError(f"CSV 읽기 실패 ({csv_path.name}): {last_err}")

    # FBref 스타일 2단 헤더 감지: 'Unnamed:' 열이 많고 첫 행에 Player/Squad가 포함된 경우
    unnamed_ratio = sum(1 for c in df.columns if str(c).startswith("Unnamed:")) / max(1, len(df.columns))
    if unnamed_ratio >= 0.4 and len(df) >= 2:
        first_row = [str(x).strip() for x in df.iloc[0].tolist()]
        if any(x.lower() in ("player", "name", "squad", "선수명") for x in first_row):
            new_cols: list[str] = []
            for top, sub in zip(df.columns, first_row):
                top_s = "" if str(top).startswith("Unnamed:") else str(top).strip()
                sub_s = "" if sub.lower() == "nan" else sub
                new_cols.append(f"{top_s}_{sub_s}".strip("_") if top_s else sub_s)
            df = df.iloc[1:].copy()
            df.columns = new_cols

    # 반복 헤더 행 제거 (FBref는 25행마다 Player 헤더를 다시 넣음)
    name_col = next((c for c in df.columns if _norm_col(c) in ("player", "name", "선수명")), None)
    if name_col:
        df = df[df[name_col].astype(str).str.strip().str.lower() != _norm_col(name_col)]

    return df.reset_index(drop=True)


def detect_source(csv_path: Path, columns: list[str]) -> str:
    """파일명과 컬럼명으로 대상 출처 키를 자동 추정한다."""
    fname = csv_path.stem.lower()
    if any(k in fname for k in ("understat", "us_")):
        return "understat"
    if any(k in fname for k in ("fotmob", "fm_")):
        return "fotmob"
    if any(k in fname for k in ("transfermarkt", "tm_", "value")):
        return "transfermarkt"
    if any(k in fname for k in ("sofascore", "ss_", "fbref", "stats", "pass", "defen", "drib")):
        return "sofascore"

    norm_cols = {_norm_col(c) for c in columns}
    if norm_cols & {"xgchain", "xgbuildup", "xg_chain", "xg_buildup"}:
        return "understat"
    if norm_cols & {"won_tackle", "effective_clearance", "accurate_pass", "won_contest"}:
        return "fotmob"
    if norm_cols & {"market_value_eur", "tm_value_eur", "dob"}:
        return "transfermarkt"
    return "sofascore"


def _map_columns(columns: list[str]) -> dict[str, str]:
    norm_to_orig = {_norm_col(c): c for c in columns}
    rename_map: dict[str, str] = {}
    for target, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            na = _norm_col(alias)
            if na in norm_to_orig and norm_to_orig[na] not in rename_map:
                rename_map[norm_to_orig[na]] = target
                break
    return rename_map


def parse_csv_records(csv_path: Path, source: str) -> list[dict[str, Any]]:
    df = read_csv_auto(csv_path)
    rename_map = _map_columns(list(df.columns))
    records: list[dict[str, Any]] = []

    for idx, row in df.iterrows():
        rec: dict[str, Any] = {
            "source": source,
            "source_id": "",
        }
        for orig_col in df.columns:
            key = rename_map.get(orig_col, _norm_col(orig_col))
            if not key or key.startswith("unnamed"):
                continue
            val = _clean_value(row[orig_col])
            if key in ("name", "team", "position", "nationality", "league"):
                rec[key] = "" if val is None else str(val)
            elif key == "id":
                rec["source_id"] = "" if val is None else str(val)
            else:
                # 같은 키가 이미 채워져 있으면 빈 값으로 덮어쓰지 않음
                if val is not None or key not in rec:
                    rec[key] = val

        name = str(rec.get("name", "")).strip()
        if not name:
            continue
        if not rec["source_id"]:
            norm_team = _norm_key(rec.get("team", ""))
            rec["source_id"] = f"csv_{_norm_key(name).replace(' ', '_')}_{norm_team.replace(' ', '_') or idx}"
        # FBref 국적 표기 'eng ENG' 정리
        if rec.get("nationality"):
            nat = rec["nationality"]
            parts = nat.split()
            if len(parts) == 2 and parts[0].islower() and parts[1].isupper():
                rec["nationality"] = parts[1]
        records.append(rec)

    return records


def load_imports_dir(
    imports_dir: Path = IMPORTS_DIR,
    source_override: str | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """data/imports/*.csv를 모두 읽어 출처별·선수별로 자동 결합해 반환한다."""
    imports_dir.mkdir(parents=True, exist_ok=True)
    csv_files = sorted(imports_dir.glob("*.csv"))
    if not csv_files:
        return {}

    buckets: dict[str, dict[str, dict[str, Any]]] = {}
    for csv_path in csv_files:
        try:
            df_peek = read_csv_auto(csv_path)
            src = source_override or detect_source(csv_path, list(df_peek.columns))
            rows = parse_csv_records(csv_path, src)
        except Exception as exc:
            LOGGER.warning("CSV 자동 로드 실패 (%s): %s", csv_path.name, exc)
            continue

        if not rows:
            LOGGER.warning("CSV 유효 선수 행 없음 (name/player 컬럼 확인 필요): %s", csv_path.name)
            continue

        src_bucket = buckets.setdefault(src, {})
        for r in rows:
            merge_key = f"{_norm_key(r.get('name'))}|{_norm_key(r.get('team'))}"
            if merge_key not in src_bucket:
                src_bucket[merge_key] = r
            else:
                existing = src_bucket[merge_key]
                for k, v in r.items():
                    if k in ("source", "source_id"):
                        continue
                    if v is not None and (existing.get(k) is None or existing.get(k) == ""):
                        existing[k] = v

        LOGGER.info("CSV 자동 로드: %s -> [%s] (%d행)", csv_path.name, src, len(rows))

    return {src: list(by_key.values()) for src, by_key in buckets.items()}


def convert_csv_to_raw_json(
    csv_path: Path,
    source: str,
    league: str,
    season: str,
    output_path: Path | None = None,
) -> Path:
    players = parse_csv_records(csv_path, source)
    out = output_path or (DATA_DIR / f"raw_{source}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "meta": {
            "source": source,
            "league": league,
            "season": season,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "imported_from": csv_path.name,
            "count": len(players),
        },
        "players": players,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s | %(message)s", datefmt="%H:%M:%S")
    parser = argparse.ArgumentParser(description="외부 CSV 스탯 자동 감지·변환기")
    parser.add_argument("--input", default="", help="특정 CSV 파일 경로 (생략 시 data/imports/*.csv 전체 자동 처리)")
    parser.add_argument(
        "--source",
        default="",
        choices=["", "understat", "sofascore", "fotmob", "transfermarkt"],
        help="강제 출처 지정 (생략 시 파일명·컬럼으로 자동 감지)",
    )
    parser.add_argument("--league", default="EPL")
    parser.add_argument("--season", default="2026/27")
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    if args.input:
        csv_path = Path(args.input)
        if not csv_path.exists():
            print(f"오류: 파일을 찾을 수 없습니다: {csv_path}")
            return 1
        df_peek = read_csv_auto(csv_path)
        src = args.source or detect_source(csv_path, list(df_peek.columns))
        out = convert_csv_to_raw_json(csv_path, src, args.league, args.season, Path(args.output) if args.output else None)
        print(f"변환 완료 [{src}]: {out}")
        return 0

    grouped = load_imports_dir(IMPORTS_DIR, source_override=args.source or None)
    if not grouped:
        print(f"처리할 CSV가 없습니다. CSV 파일을 {IMPORTS_DIR} 폴더에 넣은 뒤 다시 실행하세요.")
        return 0

    for src, rows in grouped.items():
        out = DATA_DIR / f"raw_{src}.json"
        payload = {
            "meta": {
                "source": src,
                "league": args.league,
                "season": args.season,
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "imported_from": "data/imports/*.csv",
                "count": len(rows),
            },
            "players": rows,
        }
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"변환 완료 [{src}]: {out} ({len(rows)}명)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
