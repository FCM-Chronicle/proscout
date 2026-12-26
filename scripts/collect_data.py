"""축구 스카우팅용 선수 세부 스탯 데이터 수집기 (Python 3.11+).

특징:
  - 상단 CONFIG 영역에서 대상 리그·시즌·출처·딜레이·경로 분리 관리
  - Understat / Sofascore(또는 FotMob) / Transfermarkt / PitchAPI를 독립 함수로 분리해
    특정 사이트 구조 변경이나 장애가 다른 출처 수집에 영향을 주지 않음
  - 요청 간 랜덤 딜레이(1.5~3.5초) + 지수 백오프 재시도
    (Timeout, HTTP 429/5xx, JSON 파싱 실패)
  - raw/{season}/{league}/{source}/*.json 원본 캐싱 (--refresh로 강제 갱신)
  - 콘솔 요약(성공/건너뜀/실패 건수) + logs/collect.log 에러 상세 기록
  - 1차 정제 결과를 출처별 data/raw_{source}.json으로 개별 저장 (병합 없음)

CLI 예시:
  python scripts/collect_data.py
  python scripts/collect_data.py --league LA_LIGA --season 2026/27
  python scripts/collect_data.py --action-source fotmob --sources understat,fotmob
  python scripts/collect_data.py --league EPL --season 2026/27 --refresh
  python scripts/collect_data.py --sources transfermarkt --tm-profiles
  python scripts/collect_data.py --leagues LA_LIGA,BUNDESLIGA --sources pitchapi
"""

from __future__ import annotations

import argparse
import codecs
import json
import logging
import os
import random
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

# ===========================================================================
# CONFIG (상단 설정 영역 — 리그·시즌·출처·안정성 파라미터 통합 관리)
# ===========================================================================
BASE_DIR = Path(__file__).resolve().parent.parent

CONFIG: dict[str, Any] = {
    # 기본 수집 대상: 2026/27 프리미어리그
    "DEFAULT_LEAGUE": "EPL",
    "DEFAULT_SEASON": "2026/27",
    # 세부 액션 데이터 출처: "sofascore" 또는 "fotmob"
    "ACTION_SOURCE": "sofascore",
    # 기본 수집 출처 목록 (실행 시 --sources로 덮어쓰기 가능)
    "DEFAULT_SOURCES": ["understat", "sofascore", "transfermarkt"],
    # 요청 안정성 설정
    "REQUEST_DELAY_MIN": 1.5,   # 최소 랜덤 딜레이 (초)
    "REQUEST_DELAY_MAX": 3.5,   # 최대 랜덤 딜레이 (초)
    "TIMEOUT_SECONDS": 25,      # 단일 요청 타임아웃 (초)
    "MAX_RETRIES": 3,           # 실패 시 최대 재시도 횟수
    "BACKOFF_BASE_SECONDS": 2.0,  # 지수 백오프 기본 대기 (2s -> 4s -> 8s ...)
    "RETRY_STATUS_CODES": {429, 500, 502, 503, 504},
    # 입출력 경로
    "RAW_DIR": BASE_DIR / "raw",
    "DATA_DIR": BASE_DIR / "data",
    "LOG_FILE": BASE_DIR / "logs" / "collect.log",
    # 브라우저 유사 요청 헤더 (공개 페이지 표준 접근용)
    "HTML_HEADERS": {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9,ko;q=0.8",
        "Upgrade-Insecure-Requests": "1",
    },
    "JSON_HEADERS": {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9,ko;q=0.8",
        "Cache-Control": "no-cache",
    },
    # 전 세계 주요 스카우팅 리그 사전 정의 (--league / --leagues / --list-leagues)
    # understat_slug가 None인 리그는 Understat 미지원 리그이므로 자동 건너뜀
    "LEAGUES": {
        # --- 유럽 5대 리그 ---
        "EPL": {
            "display_name": "Premier League (England)",
            "understat_slug": "EPL",
            "sofascore_tournament_id": 17,
            "fotmob_league_id": 47,
            "transfermarkt_slug": "premier-league",
            "transfermarkt_code": "GB1",
        },
        "LA_LIGA": {
            "display_name": "La Liga (Spain)",
            "understat_slug": "La_liga",
            "sofascore_tournament_id": 8,
            "fotmob_league_id": 87,
            "transfermarkt_slug": "laliga",
            "transfermarkt_code": "ES1",
        },
        "BUNDESLIGA": {
            "display_name": "Bundesliga (Germany)",
            "understat_slug": "Bundesliga",
            "sofascore_tournament_id": 35,
            "fotmob_league_id": 54,
            "transfermarkt_slug": "bundesliga",
            "transfermarkt_code": "L1",
        },
        "SERIE_A": {
            "display_name": "Serie A (Italy)",
            "understat_slug": "Serie_A",
            "sofascore_tournament_id": 23,
            "fotmob_league_id": 55,
            "transfermarkt_slug": "serie-a",
            "transfermarkt_code": "IT1",
        },
        "LIGUE_1": {
            "display_name": "Ligue 1 (France)",
            "understat_slug": "Ligue_1",
            "sofascore_tournament_id": 34,
            "fotmob_league_id": 53,
            "transfermarkt_slug": "ligue-1",
            "transfermarkt_code": "FR1",
        },
        # --- 유럽 주요 스카우팅 리그 (네덜란드/포르투갈/벨기에 등) ---
        "EREDIVISIE": {
            "display_name": "Eredivisie (Netherlands)",
            "understat_slug": None,
            "sofascore_tournament_id": 37,
            "fotmob_league_id": 57,
            "transfermarkt_slug": "eredivisie",
            "transfermarkt_code": "NL1",
        },
        "LIGA_PORTUGAL": {
            "display_name": "Liga Portugal (Portugal)",
            "understat_slug": None,
            "sofascore_tournament_id": 238,
            "fotmob_league_id": 61,
            "transfermarkt_slug": "liga-portugal",
            "transfermarkt_code": "PO1",
        },
        "JUPILER_PRO": {
            "display_name": "Jupiler Pro League (Belgium)",
            "understat_slug": None,
            "sofascore_tournament_id": 38,
            "fotmob_league_id": 45,
            "transfermarkt_slug": "jupiler-pro-league",
            "transfermarkt_code": "BE1",
        },
        "CHAMPIONSHIP": {
            "display_name": "Championship (England 2nd)",
            "understat_slug": None,
            "sofascore_tournament_id": 18,
            "fotmob_league_id": 48,
            "transfermarkt_slug": "championship",
            "transfermarkt_code": "GB2",
        },
        "SUPER_LIG": {
            "display_name": "Süper Lig (Turkey)",
            "understat_slug": None,
            "sofascore_tournament_id": 52,
            "fotmob_league_id": 71,
            "transfermarkt_slug": "super-lig",
            "transfermarkt_code": "TR1",
        },
        "SCOTLAND": {
            "display_name": "Scottish Premiership (Scotland)",
            "understat_slug": None,
            "sofascore_tournament_id": 36,
            "fotmob_league_id": 64,
            "transfermarkt_slug": "scottish-premiership",
            "transfermarkt_code": "SC1",
        },
        "AUSTRIA": {
            "display_name": "Bundesliga (Austria)",
            "understat_slug": None,
            "sofascore_tournament_id": 45,
            "fotmob_league_id": 38,
            "transfermarkt_slug": "bundesliga",
            "transfermarkt_code": "A1",
        },
        "DENMARK": {
            "display_name": "Superligaen (Denmark)",
            "understat_slug": None,
            "sofascore_tournament_id": 39,
            "fotmob_league_id": 46,
            "transfermarkt_slug": "superligaen",
            "transfermarkt_code": "DK1",
        },
        "NORWAY": {
            "display_name": "Eliteserien (Norway)",
            "understat_slug": None,
            "sofascore_tournament_id": 20,
            "fotmob_league_id": 59,
            "transfermarkt_slug": "eliteserien",
            "transfermarkt_code": "NO1",
        },
        "GREECE": {
            "display_name": "Super League (Greece)",
            "understat_slug": None,
            "sofascore_tournament_id": 185,
            "fotmob_league_id": 135,
            "transfermarkt_slug": "super-league-1",
            "transfermarkt_code": "GR1",
        },
        "SWITZERLAND": {
            "display_name": "Super League (Switzerland)",
            "understat_slug": None,
            "sofascore_tournament_id": 215,
            "fotmob_league_id": 69,
            "transfermarkt_slug": "super-league",
            "transfermarkt_code": "C1",
        },
        # --- 미주 / 아시아 주요 리그 ---
        "BRAZIL": {
            "display_name": "Brasileirão Série A (Brazil)",
            "understat_slug": None,
            "sofascore_tournament_id": 325,
            "fotmob_league_id": 268,
            "transfermarkt_slug": "campeonato-brasileiro-serie-a",
            "transfermarkt_code": "BRA1",
        },
        "MLS": {
            "display_name": "MLS (USA/Canada)",
            "understat_slug": None,
            "sofascore_tournament_id": 242,
            "fotmob_league_id": 130,
            "transfermarkt_slug": "major-league-soccer",
            "transfermarkt_code": "MLS1",
        },
        "K_LEAGUE": {
            "display_name": "K League 1 (South Korea)",
            "understat_slug": None,
            "sofascore_tournament_id": 410,
            "fotmob_league_id": 9080,
            "transfermarkt_slug": "k-league-1",
            "transfermarkt_code": "RSK1",
        },
        "J1_LEAGUE": {
            "display_name": "J1 League (Japan)",
            "understat_slug": None,
            "sofascore_tournament_id": 196,
            "fotmob_league_id": 126,
            "transfermarkt_slug": "j1-league",
            "transfermarkt_code": "JAP1",
        },
        "SAUDI": {
            "display_name": "Saudi Pro League (Saudi Arabia)",
            "understat_slug": None,
            "sofascore_tournament_id": 955,
            "fotmob_league_id": 536,
            "transfermarkt_slug": "saudi-pro-league",
            "transfermarkt_code": "SA1",
        },
        "MEXICO": {
            "display_name": "Liga MX (Mexico)",
            "understat_slug": None,
            "sofascore_tournament_id": 11621,
            "fotmob_league_id": 230,
            "transfermarkt_slug": "liga-mx-apertura",
            "transfermarkt_code": "MEX1",
        },
    },
    # Sofascore 시즌 통계 요청 필드
    # 참고: 전진 패스는 공개 엔드포인트의 accurateFinalThirdPasses / accurateLongBalls를 함께 수집
    "SOFASCORE_FIELDS": [
        "rating",
        "appearances",
        "minutesPlayed",
        "goals",
        "assists",
        "expectedGoals",
        "expectedAssists",
        "totalShots",
        "shotsOnTarget",
        "keyPasses",
        "bigChancesCreated",
        "bigChancesMissed",
        "accuratePasses",
        "totalPasses",
        "accuratePassesPercentage",
        "accurateFinalThirdPasses",
        "accurateLongBalls",
        "accurateLongBallsPercentage",
        "accurateCrosses",
        "successfulDribbles",
        "totalContest",
        "successfulDribblesPercentage",
        "tackles",
        "interceptions",
        "clearances",
        "blockedShots",
        "totalDuelsWon",
        "totalDuelsWonPercentage",
        "aerialDuelsWon",
        "aerialDuelsWonPercentage",
        "groundDuelsWon",
        "groundDuelsWonPercentage",
        "fouls",
        "wasFouled",
        "possessionLost",
        "yellowCards",
        "redCards",
        "saves",
        "cleanSheet",
        "goalsConceded",
    ],
    # FotMob deep stats 요청 지표 목록 (ACTION_SOURCE="fotmob" 시 사용)
    "FOTMOB_STATS": [
        "rating",
        "goals",
        "goal_assist",
        "expected_goals",
        "expected_assists",
        "total_scoring_att",
        "ontarget_scoring_att",
        "big_chance_created",
        "total_att_assist",
        "accurate_pass",
        "accurate_pass_percent",
        "accurate_long_balls",
        "passes_into_final_third",
        "won_contest",
        "won_tackle",
        "interception",
        "effective_clearance",
        "duel_won",
        "aerial_won",
        "ground_duel_won",
        "fouls",
        "was_fouled",
        "yellow_card",
        "red_card",
        "saves",
        "clean_sheet",
    ],
}


# ===========================================================================
# 로깅 & 통계 구조체
# ===========================================================================
LOGGER = logging.getLogger("scout.collect")


@dataclass
class RunCounters:
    """요청 단위 성공 / 건너뜀(캐시 히트) / 실패 카운터."""

    succeeded: int = 0
    skipped: int = 0
    failed: int = 0

    def add(self, other: "RunCounters") -> None:
        self.succeeded += other.succeeded
        self.skipped += other.skipped
        self.failed += other.failed


@dataclass
class SourceResult:
    """단일 출처 수집 결과."""

    source: str
    records: list[dict[str, Any]] = field(default_factory=list)
    counters: RunCounters = field(default_factory=RunCounters)
    output_path: Path | None = None
    error: str | None = None


def setup_logging(log_file: Path) -> None:
    """콘솔(INFO) + logs/collect.log(DEBUG, 에러 상세 포함) 이중 로깅."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    LOGGER.setLevel(logging.DEBUG)
    LOGGER.handlers.clear()

    fmt = logging.Formatter(
        "[%(asctime)s] %(levelname)-7s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    console.setFormatter(fmt)
    LOGGER.addHandler(console)

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(fmt)
    LOGGER.addHandler(file_handler)


# ===========================================================================
# 공통 유틸
# ===========================================================================
def normalize_season(raw_season: str) -> tuple[str, str, str]:
    """입력 시즌 문자열을 (표시용 '2026/27', 경로용 '2026-27', 시작연도 '2026')로 변환."""
    s = str(raw_season).strip()
    m = re.match(r"^(\d{4})(?:[/\-](\d{2,4}))?$", s)
    if m:
        start = int(m.group(1))
        end_short = (start + 1) % 100
        return f"{start}/{end_short:02d}", f"{start}-{end_short:02d}", str(start)
    safe = re.sub(r"[^A-Za-z0-9._-]", "-", s)
    return s, safe, s


def season_label_variants(start_year: str) -> list[str]:
    """사이트별 시즌 표기 매칭 후보 리스트."""
    if start_year.isdigit():
        y = int(start_year)
        y2 = y + 1
        return [
            f"{y % 100:02d}/{y2 % 100:02d}",
            f"{y}/{y2 % 100:02d}",
            f"{y}/{y2}",
            f"{y % 100:02d}-{y2 % 100:02d}",
            f"{y}-{y2}",
            str(y),
        ]
    return [start_year]


def to_float(val: Any) -> float | None:
    if val is None or val == "" or val == "-":
        return None
    try:
        return float(str(val).replace(",", "").strip())
    except (ValueError, TypeError):
        return None


def to_int(val: Any) -> int | None:
    f = to_float(val)
    return int(round(f)) if f is not None else None


def camel_to_snake(name: str) -> str:
    s1 = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s1).lower()


def looks_like_challenge_page(text: str) -> bool:
    """차단/인증/점검 페이지를 캐싱하지 않도록 감지 (우회 시도 금지)."""
    head = text[:4000].lower()
    tail = text[-1000:].lower()
    markers = (
        "cf-browser-verification",
        "just a moment...",
        "attention required! | cloudflare",
        "g-recaptcha",
        "hcaptcha",
        "verify you are human",
        "/css/errors.css",
        "we will come back soon",
    )
    return any(m in head or m in tail for m in markers)


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _display_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(BASE_DIR.resolve()))
    except ValueError:
        return str(path)


def save_cleaned_source(
    source: str,
    league_key: str,
    season_display: str,
    players: list[dict[str, Any]],
) -> Path:
    """1차 정제 결과를 같은 시즌의 기존 리그 데이터와 합쳐 저장한다."""
    out_path = Path(CONFIG["DATA_DIR"]) / f"raw_{source}.json"
    combined_players = list(players)
    if out_path.exists():
        try:
            existing = json.loads(out_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            LOGGER.error("기존 출처 파일을 읽을 수 없어 덮어쓰기를 중단합니다 (%s): %s", out_path, exc)
            raise
        if not isinstance(existing, dict) or not isinstance(existing.get("meta"), dict):
            raise ValueError(f"기존 출처 파일 형식이 올바르지 않습니다: {out_path}")
        if existing["meta"].get("season") == season_display:
            existing_players = existing.get("players")
            if not isinstance(existing_players, list) or not all(
                isinstance(record, dict) for record in existing_players
            ):
                raise ValueError(f"기존 선수 데이터 형식이 올바르지 않습니다: {out_path}")

            combined_by_key: dict[str, dict[str, Any]] = {}

            def record_key(record: dict[str, Any], fallback_index: int) -> str:
                league = str(record.get("league") or league_key).upper()
                source_id = record.get("source_id")
                if source_id:
                    return f"{league}|{source_id}"
                name = str(record.get("name") or "").strip().casefold()
                team = str(record.get("team") or "").strip().casefold()
                return f"{league}|{name}|{team}|{fallback_index}"

            for index, record in enumerate(existing_players):
                combined_by_key[record_key(record, index)] = record
            for index, record in enumerate(combined_players):
                record.setdefault("league", league_key)
                combined_by_key[record_key(record, index)] = record
            combined_players = list(combined_by_key.values())
            LOGGER.info(
                "같은 시즌 기존 리그 데이터를 유지해 병합: %s (%d명)",
                _display_path(out_path),
                len(combined_players),
            )

    all_leagues = sorted(
        {str(record.get("league") or league_key) for record in combined_players}
    )
    envelope = {
        "meta": {
            "source": source,
            "league": ",".join(all_leagues),
            "season": season_display,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "count": len(combined_players),
        },
        "players": combined_players,
    }
    write_json(out_path, envelope)
    return out_path


# ===========================================================================
# HTTP 클라이언트 (랜덤 딜레이 + 지수 백오프 재시도 + JSON 원본 캐싱)
# ===========================================================================
class CachedHttpClient:
    """모든 원본 응답(HTML 포함)을 JSON 봉투 형태로 raw/{season}/{league}/{source}/에 캐싱."""

    def __init__(self, refresh: bool = False) -> None:
        self.session = requests.Session()
        self.refresh = refresh
        self.delay_min = float(CONFIG["REQUEST_DELAY_MIN"])
        self.delay_max = float(CONFIG["REQUEST_DELAY_MAX"])
        self.timeout = int(CONFIG["TIMEOUT_SECONDS"])
        self.max_retries = int(CONFIG["MAX_RETRIES"])
        self.backoff_base = float(CONFIG["BACKOFF_BASE_SECONDS"])
        self.retry_codes = set(CONFIG["RETRY_STATUS_CODES"])
        self._has_requested = False

    def _random_delay(self) -> None:
        if self._has_requested and self.delay_max > 0:
            wait = random.uniform(self.delay_min, self.delay_max)
            LOGGER.debug("랜덤 딜레이 대기: %.2f초", wait)
            time.sleep(wait)

    def _backoff_sleep(self, attempt: int, retry_after_header: str | None = None) -> None:
        delay = self.backoff_base * (2 ** (attempt - 1)) + random.uniform(0.3, 1.2)
        if retry_after_header and retry_after_header.strip().isdigit():
            delay = max(delay, float(retry_after_header.strip()))
        LOGGER.debug("재시도 백오프 대기: %.2f초 (attempt=%d)", delay, attempt)
        time.sleep(delay)

    def _read_cache(self, cache_path: Path, counters: RunCounters) -> dict[str, Any] | None:
        if self.refresh or not cache_path.exists() or cache_path.stat().st_size == 0:
            return None
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and ("data" in payload or "body" in payload):
                counters.skipped += 1
                LOGGER.info("[SKIP/CACHE] %s", _display_path(cache_path))
                return payload
        except (OSError, json.JSONDecodeError) as exc:
            LOGGER.warning("캐시 파일 손상 -> 재요청 시도 (%s): %s", cache_path, exc)
        return None

    def fetch(
        self,
        url: str,
        cache_path: Path,
        counters: RunCounters,
        *,
        expect_json: bool = False,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any | None:
        """원본 JSON(dict/list) 또는 HTML(str)을 반환. 실패 시 None."""
        cached = self._read_cache(cache_path, counters)
        if cached is not None:
            return cached.get("data") if expect_json else cached.get("body")

        req_headers = headers or (CONFIG["JSON_HEADERS"] if expect_json else CONFIG["HTML_HEADERS"])
        last_error = ""

        for attempt in range(1, self.max_retries + 2):
            self._random_delay()
            self._has_requested = True
            try:
                LOGGER.info("[GET] %s (시도 %d/%d)", url, attempt, self.max_retries + 1)
                resp = self.session.get(url, headers=req_headers, params=params, timeout=self.timeout)
                status = resp.status_code

                if status == 200:
                    if expect_json:
                        try:
                            data = resp.json()
                        except ValueError as exc:
                            last_error = f"JSON 파싱 실패: {exc}"
                            LOGGER.warning("%s (%s)", last_error, url)
                            if attempt <= self.max_retries:
                                self._backoff_sleep(attempt)
                                continue
                            break
                        envelope = {
                            "url": resp.url,
                            "fetched_at": datetime.now(timezone.utc).isoformat(),
                            "status_code": status,
                            "content_type": resp.headers.get("Content-Type", ""),
                            "data": data,
                        }
                        write_json(cache_path, envelope)
                        counters.succeeded += 1
                        return data

                    # HTML 응답 처리
                    body = resp.text
                    if looks_like_challenge_page(body):
                        last_error = "차단/인증 페이지 감지됨 (우회하지 않고 건너뜀)"
                        LOGGER.warning("%s: %s", last_error, url)
                        counters.failed += 1
                        return None

                    envelope = {
                        "url": resp.url,
                        "fetched_at": datetime.now(timezone.utc).isoformat(),
                        "status_code": status,
                        "content_type": resp.headers.get("Content-Type", ""),
                        "body": body,
                    }
                    write_json(cache_path, envelope)
                    counters.succeeded += 1
                    return body

                # 재시도 대상 HTTP 에러 (429, 500, 502, 503, 504)
                if status in self.retry_codes:
                    last_error = f"HTTP {status}"
                    LOGGER.warning("일시적 응답 오류 %s (%s)", last_error, url)
                    if attempt <= self.max_retries:
                        self._backoff_sleep(attempt, resp.headers.get("Retry-After"))
                        continue
                    break

                # 재시도 불가 응답 (401, 403, 404 등)
                last_error = f"HTTP {status} (재시도 제외)"
                LOGGER.warning("요청 중단 %s (%s)", last_error, url)
                counters.failed += 1
                return None

            except requests.Timeout as exc:
                last_error = f"Timeout: {exc}"
                LOGGER.warning("요청 타임아웃 (%s): %s", url, exc)
                if attempt <= self.max_retries:
                    self._backoff_sleep(attempt)
                    continue
            except requests.RequestException as exc:
                last_error = f"RequestException: {exc}"
                LOGGER.warning("네트워크 오류 (%s): %s", url, exc)
                if attempt <= self.max_retries:
                    self._backoff_sleep(attempt)
                    continue

        LOGGER.error("최종 요청 실패 (%s) | 원인: %s", url, last_error)
        counters.failed += 1
        return None


# ===========================================================================
# PitchAPI advanced player analytics
# ===========================================================================
PITCHAPI_BASE_URL = "https://api.pitchapi.dev/v1"
PITCHAPI_LEAGUE_ALIASES: dict[str, set[str]] = {
    "EPL": {"premierleague"},
    "LA_LIGA": {"laliga", "spanishlaliga"},
    "BUNDESLIGA": {"bundesliga"},
    "SERIE_A": {"seriea", "italianseriea"},
    "LIGUE_1": {"ligue1", "frenchligue1"},
    "EREDIVISIE": {"eredivisie"},
    "JUPILER_PRO": {"firstdivisiona", "belgianfirstdivisiona", "jupilerproleague"},
    "LIGA_PORTUGAL": {"ligaportugal", "ligaportugalbetclic", "primeiraliga"},
}
PITCHAPI_COUNTRY_ALIASES: dict[str, set[str]] = {
    "EPL": {"england", "eng"},
    "LA_LIGA": {"spain", "es", "esp"},
    "BUNDESLIGA": {"germany", "de", "deu", "ger"},
    "SERIE_A": {"italy", "it", "ita"},
    "LIGUE_1": {"france", "fr", "fra"},
    "EREDIVISIE": {"netherlands", "nl", "nld", "ned"},
    "JUPILER_PRO": {"belgium", "be", "bel"},
    "LIGA_PORTUGAL": {"portugal", "pt", "prt", "por"},
}
PITCHAPI_STAT_GROUPS = (
    "carrying",
    "creation",
    "defending",
    "goalkeeping",
    "passing",
    "possession_value",
)
PITCHAPI_AVERAGE_DENOMINATORS = {
    "goalkeeping_avg_pass_length": "goalkeeping_distributions",
    "goalkeeping_claim_rate": "goalkeeping_claims",
    "goalkeeping_distribution_accuracy": "goalkeeping_distributions",
    "goalkeeping_launch_pct": "goalkeeping_distributions",
    "passing_pass_accuracy": "passing_passes",
}


def _pitchapi_name_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _pitchapi_country_keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return {
            _pitchapi_name_key(value.get(key))
            for key in ("name", "code", "alpha2", "alpha3")
            if value.get(key)
        }
    key = _pitchapi_name_key(value)
    return {key} if key else set()


def _flatten_pitchapi_metrics(
    value: dict[str, Any],
    prefix: str = "",
) -> dict[str, int | float]:
    flattened: dict[str, int | float] = {}
    for key, item in value.items():
        field_name = f"{prefix}_{camel_to_snake(str(key))}" if prefix else camel_to_snake(str(key))
        if isinstance(item, dict):
            flattened.update(_flatten_pitchapi_metrics(item, field_name))
        elif isinstance(item, (int, float)) and not isinstance(item, bool):
            flattened[field_name] = item
    return flattened


def _is_pitchapi_average_metric(metric: str) -> bool:
    return (
        "_avg_" in f"_{metric}_"
        or metric.endswith(("_accuracy", "_percentage", "_percent", "_pct", "_rate"))
    )


def collect_pitchapi(
    client: CachedHttpClient,
    league_key: str,
    season_path: str,
    season_display: str,
    start_year: str,
    api_key: str,
    *,
    save_output: bool = True,
    probe_only: bool = False,
) -> SourceResult:
    """PitchAPI: 경기별 advanced player 수치와 슈팅 xG/xGOT를 시즌 합산한다."""
    result = SourceResult(source="pitchapi")
    aliases = PITCHAPI_LEAGUE_ALIASES.get(league_key)
    if not aliases:
        result.error = f"PitchAPI 리그 매핑이 없습니다: {league_key}"
        LOGGER.error(result.error)
        return result

    headers = {"X-API-KEY": api_key, "Accept": "application/json"}
    cache_root = Path(CONFIG["RAW_DIR"]) / season_path
    catalog = client.fetch(
        f"{PITCHAPI_BASE_URL}/leagues",
        cache_root / "_pitchapi" / "leagues.json",
        result.counters,
        expect_json=True,
        headers=headers,
    )
    catalog_data = catalog.get("data") if isinstance(catalog, dict) else None
    catalog_leagues = catalog_data.get("leagues") if isinstance(catalog_data, dict) else None
    if not isinstance(catalog_leagues, list):
        result.error = "PitchAPI 리그 목록 응답에 data.leagues가 없습니다."
        LOGGER.error(result.error)
        return result

    name_matches = [
        item
        for item in catalog_leagues
        if isinstance(item, dict) and _pitchapi_name_key(item.get("name")) in aliases
    ]
    country_aliases = PITCHAPI_COUNTRY_ALIASES.get(league_key, set())
    country_matches = [
        item
        for item in name_matches
        if (
            _pitchapi_country_keys(item.get("country"))
            | _pitchapi_country_keys(item.get("country_code"))
        )
        & country_aliases
    ]
    league_matches = country_matches or (
        name_matches
        if len(name_matches) == 1
        and not any(item.get("country") for item in name_matches)
        else []
    )
    if len(league_matches) != 1:
        names = [str(item.get("name", "")) for item in league_matches]
        result.error = f"PitchAPI 리그를 하나로 식별할 수 없습니다: {league_key} ({names})"
        LOGGER.error(result.error)
        return result

    api_league = league_matches[0]
    api_league_id = api_league.get("id")
    if not isinstance(api_league_id, str) or not api_league_id:
        result.error = f"PitchAPI 리그 ID가 올바르지 않습니다: {league_key}"
        LOGGER.error(result.error)
        return result

    api_season = (
        f"{start_year}/{int(start_year) + 1}"
        if start_year.isdigit()
        else season_display
    )
    available_seasons = api_league.get("seasons")
    if (
        isinstance(available_seasons, list)
        and available_seasons
        and all(isinstance(season, str) for season in available_seasons)
    ):
        season_keys = {_pitchapi_name_key(season) for season in available_seasons}
        if _pitchapi_name_key(api_season) not in season_keys:
            result.error = (
                f"PitchAPI에서 {league_key} 시즌 {api_season}을 찾을 수 없습니다 "
                f"(사용 가능: {available_seasons})"
            )
            LOGGER.error(result.error)
            return result

    matches = client.fetch(
        f"{PITCHAPI_BASE_URL}/leagues/{api_league_id}/matches",
        cache_root / league_key / "pitchapi" / "matches.json",
        result.counters,
        expect_json=True,
        headers=headers,
        params={"season": api_season, "status": "played"},
    )
    match_data = matches.get("data") if isinstance(matches, dict) else None
    match_rows = match_data.get("matches") if isinstance(match_data, dict) else None
    if not isinstance(match_rows, list):
        result.error = f"PitchAPI 경기 목록 응답에 data.matches가 없습니다: {league_key}"
        LOGGER.error(result.error)
        return result

    players_by_id: dict[str, dict[str, Any]] = {}
    averages_by_id: dict[str, dict[str, list[float]]] = {}

    def get_player_record(
        player_ref: Any,
        team_id: Any,
        team_names: dict[str, str],
    ) -> tuple[str, dict[str, Any]] | None:
        if not isinstance(player_ref, dict):
            return None
        player_id = player_ref.get("id")
        name = player_ref.get("name")
        if not player_id or not isinstance(name, str) or not name.strip():
            return None
        player_key = str(player_id)
        record = players_by_id.get(player_key)
        if record is None:
            record = {
                "source": "pitchapi",
                "source_id": f"{league_key}:{player_key}",
                "name": name.strip(),
                "team": "",
                "league": league_key,
                "minutes": 0,
                "appearances": 0,
                "shots": 0,
                "shots_on_target": 0,
                "xg": 0.0,
                "xgot": 0.0,
            }
            players_by_id[player_key] = record
        if team_id is not None:
            record["team"] = team_names.get(str(team_id), record["team"])
        return player_key, record

    ordered_matches = sorted(
        (match for match in match_rows if isinstance(match, dict)),
        key=lambda match: str(
            match.get("time_utc")
            or match.get("kickoff_time")
            or match.get("date")
            or ""
        ),
    )
    probed_match = False
    for match in ordered_matches:
        match_id = match.get("id")
        if not isinstance(match_id, str) or not match_id:
            LOGGER.warning("PitchAPI 경기 ID가 없어 건너뜀: %s", league_key)
            continue

        team_names: dict[str, str] = {}
        for side in ("home_team", "away_team"):
            team = match.get(side)
            if isinstance(team, dict) and team.get("id") is not None and team.get("name"):
                team_names[str(team["id"])] = str(team["name"])

        match_cache = cache_root / league_key / "pitchapi" / match_id
        advanced = client.fetch(
            f"{PITCHAPI_BASE_URL}/matches/{match_id}/advanced/players",
            match_cache / "advanced_players.json",
            result.counters,
            expect_json=True,
            headers=headers,
        )
        advanced_data = advanced.get("data") if isinstance(advanced, dict) else None
        advanced_players = advanced_data.get("players") if isinstance(advanced_data, dict) else None
        if not isinstance(advanced_players, list):
            LOGGER.debug("PitchAPI advanced player 데이터 없음: %s", match_id)
            continue

        for row in advanced_players:
            if not isinstance(row, dict):
                continue
            player = get_player_record(row.get("player"), row.get("team_id"), team_names)
            if player is None:
                continue
            player_key, record = player
            minutes = row.get("minutes_played")
            minutes = (
                float(minutes)
                if isinstance(minutes, (int, float)) and not isinstance(minutes, bool)
                else 0.0
            )
            record["minutes"] += minutes
            if minutes > 0:
                record["appearances"] += 1

            row_metrics: dict[str, int | float] = {}
            for group in PITCHAPI_STAT_GROUPS:
                group_data = row.get(group)
                if not isinstance(group_data, dict):
                    continue
                row_metrics.update(_flatten_pitchapi_metrics(group_data, group))

            for metric, value in row_metrics.items():
                if not _is_pitchapi_average_metric(metric):
                    record[metric] = record.get(metric, 0) + value
            for metric, value in row_metrics.items():
                denominator_name = PITCHAPI_AVERAGE_DENOMINATORS.get(metric)
                denominator = row_metrics.get(denominator_name) if denominator_name else None
                if isinstance(denominator, (int, float)) and denominator > 0:
                    accumulator = averages_by_id.setdefault(player_key, {}).setdefault(metric, [0.0, 0.0])
                    accumulator[0] += float(value) * denominator
                    accumulator[1] += denominator

        if probe_only:
            probed_match = True
            break

        shots = client.fetch(
            f"{PITCHAPI_BASE_URL}/matches/{match_id}/shots",
            match_cache / "shots.json",
            result.counters,
            expect_json=True,
            headers=headers,
        )
        shots_data = shots.get("data") if isinstance(shots, dict) else None
        periods = shots_data.get("periods") if isinstance(shots_data, dict) else None
        if not isinstance(periods, list):
            continue
        for period in periods:
            if not isinstance(period, dict) or not isinstance(period.get("shots"), list):
                continue
            for shot in period["shots"]:
                if not isinstance(shot, dict):
                    continue
                player = get_player_record(shot.get("player"), shot.get("team_id"), team_names)
                if player is None:
                    continue
                _, record = player
                record["shots"] += 1
                if shot.get("is_on_target") is True:
                    record["shots_on_target"] += 1
                xg = shot.get("expected_goals")
                if isinstance(xg, (int, float)) and not isinstance(xg, bool):
                    record["xg"] += xg
                xgot = shot.get("expected_goals_on_target")
                if isinstance(xgot, (int, float)) and not isinstance(xgot, bool):
                    record["xgot"] += xgot

    for player_key, record in players_by_id.items():
        for metric, (weighted_total, minutes_total) in averages_by_id.get(player_key, {}).items():
            if minutes_total > 0:
                record[metric] = weighted_total / minutes_total
        record["minutes"] = round(record["minutes"], 1)
        record["xg"] = round(record["xg"], 3)
        record["xgot"] = round(record["xgot"], 3)

    result.records = list(players_by_id.values())
    if save_output:
        result.output_path = save_cleaned_source(
            "pitchapi",
            league_key,
            season_display,
            result.records,
        )
    if probe_only:
        if not probed_match:
            result.error = f"PitchAPI에 확인할 완료 경기가 없습니다: {league_key}"
            LOGGER.warning(result.error)
        else:
            LOGGER.info(
                "PitchAPI 데이터 확인 [%s]: 첫 경기 선수 %d명",
                league_key,
                len(result.records),
            )
    else:
        LOGGER.info("PitchAPI 수집 완료 [%s]: %d명", league_key, len(result.records))
    return result


# ===========================================================================
# 1. Understat 수집 함수
# ===========================================================================
def _parse_understat_players_html(html: str) -> list[dict[str, Any]] | None:
    soup = BeautifulSoup(html, "lxml")
    for script in soup.find_all("script"):
        txt = script.string or ""
        if "playersData" not in txt:
            continue
        m = re.search(r"playersData\s*=\s*JSON\.parse\('(.*?)'\)", txt, re.DOTALL)
        if not m:
            continue
        try:
            decoded = codecs.getdecoder("unicode-escape")(m.group(1))[0]
            data = json.loads(decoded)
            if isinstance(data, list):
                return data
        except Exception as exc:
            LOGGER.warning("Understat playersData 디코딩 실패: %s", exc)
    return None


def collect_understat(
    client: CachedHttpClient,
    league_key: str,
    league_cfg: dict[str, Any],
    season_path: str,
    season_display: str,
    start_year: str,
) -> SourceResult:
    """Understat: xG, xA, npxG, xGChain, xGBuildup, 슈팅, 키패스, 출전 시간 수집."""
    result = SourceResult(source="understat")
    slug = league_cfg.get("understat_slug")
    if not slug:
        LOGGER.info("Understat 미지원 리그 건너뜀: %s (5대 리그만 지원)", league_key)
        return result
    cache_dir = Path(CONFIG["RAW_DIR"]) / season_path / league_key / "understat"

    page_url = f"https://understat.com/league/{slug}/{start_year}"
    raw_players: list[dict[str, Any]] | None = None

    html = client.fetch(page_url, cache_dir / "league_page.json", result.counters, expect_json=False)
    if isinstance(html, str):
        raw_players = _parse_understat_players_html(html)
        if not raw_players:
            LOGGER.warning("Understat HTML 내 playersData 미발견 -> AJAX 폴백 시도")

    if not raw_players:
        ajax_url = f"https://understat.com/getLeagueData/{slug}/{start_year}"
        ajax_headers = {
            **CONFIG["JSON_HEADERS"],
            "X-Requested-With": "XMLHttpRequest",
            "Referer": page_url,
        }
        payload = client.fetch(
            ajax_url,
            cache_dir / "league_ajax.json",
            result.counters,
            expect_json=True,
            headers=ajax_headers,
        )
        if isinstance(payload, dict) and isinstance(payload.get("players"), list):
            raw_players = payload["players"]

    if not raw_players:
        result.error = "Understat 선수 목록 추출 실패 (구조 변경 또는 시즌 미개시 가능)"
        LOGGER.error(result.error)
        return result

    for p in raw_players:
        if not isinstance(p, dict):
            continue
        name = str(p.get("player_name", "")).strip()
        if not name:
            continue
        result.records.append(
            {
                "source": "understat",
                "source_id": str(p.get("id", "")),
                "name": name,
                "team": str(p.get("team_title", "")).split(",")[0].strip(),
                "teams_all": str(p.get("team_title", "")).strip(),
                "position": str(p.get("position", "")).strip(),
                "games": to_int(p.get("games")),
                "minutes": to_int(p.get("time")) or 0,
                "goals": to_int(p.get("goals")),
                "npg": to_int(p.get("npg")),
                "xG": to_float(p.get("xG")),
                "npxG": to_float(p.get("npxG")),
                "assists": to_int(p.get("assists")),
                "xA": to_float(p.get("xA")),
                "xGChain": to_float(p.get("xGChain")),
                "xGBuildup": to_float(p.get("xGBuildup")),
                "shots": to_int(p.get("shots")),
                "key_passes": to_int(p.get("key_passes")),
                "yellow_cards": to_int(p.get("yellow_cards")),
                "red_cards": to_int(p.get("red_cards")),
            }
        )

    result.output_path = save_cleaned_source("understat", league_key, season_display, result.records)
    return result


# ===========================================================================
# 2A. Sofascore 수집 함수
# ===========================================================================
def _pick_sofascore_season(seasons_data: dict[str, Any], start_year: str) -> tuple[int | None, str]:
    seasons = seasons_data.get("seasons")
    if not isinstance(seasons, list):
        return None, ""
    for candidate in season_label_variants(start_year):
        for s in seasons:
            yr = str(s.get("year", "")).strip()
            nm = str(s.get("name", "")).strip()
            if yr == candidate or candidate in nm:
                return to_int(s.get("id")), nm or yr
    preview = ", ".join(f"{s.get('year')}({s.get('id')})" for s in seasons[:5])
    LOGGER.warning("Sofascore 시즌 '%s' 미발견. 최근 시즌 목록: %s", start_year, preview)
    return None, ""


def collect_sofascore(
    client: CachedHttpClient,
    league_key: str,
    league_cfg: dict[str, Any],
    season_path: str,
    season_display: str,
    start_year: str,
) -> SourceResult:
    """Sofascore: 패스, 파이널 서드 전진 패스, 드리블, 태클, 인터셉트, 걷어내기, 경합, 평점 수집."""
    result = SourceResult(source="sofascore")
    tid = league_cfg["sofascore_tournament_id"]
    cache_dir = Path(CONFIG["RAW_DIR"]) / season_path / league_key / "sofascore"
    headers = {
        **CONFIG["JSON_HEADERS"],
        "Origin": "https://www.sofascore.com",
        "Referer": "https://www.sofascore.com/",
    }

    seasons_url = f"https://api.sofascore.com/api/v1/unique-tournament/{tid}/seasons"
    seasons_data = client.fetch(
        seasons_url,
        cache_dir / "seasons.json",
        result.counters,
        expect_json=True,
        headers=headers,
    )
    if not isinstance(seasons_data, dict):
        result.error = "Sofascore 시즌 목록 조회 실패"
        LOGGER.error(result.error)
        return result

    season_id, season_name = _pick_sofascore_season(seasons_data, start_year)
    if not season_id:
        result.error = f"Sofascore에서 {season_display} 시즌 ID를 찾지 못함"
        LOGGER.error(result.error)
        return result
    LOGGER.info("Sofascore 시즌 확인: %s (id=%s)", season_name, season_id)

    fields_param = ",".join(CONFIG["SOFASCORE_FIELDS"])
    limit = 100
    offset = 0
    seen_ids: set[str] = set()
    year_num = int(start_year) if start_year.isdigit() else None

    for page in range(15):
        stats_url = f"https://api.sofascore.com/api/v1/unique-tournament/{tid}/season/{season_id}/statistics"
        params = {
            "limit": limit,
            "offset": offset,
            "order": "-minutesPlayed",
            "accumulation": "total",
            "fields": fields_param,
        }
        payload = client.fetch(
            stats_url,
            cache_dir / f"stats_page_{page:02d}.json",
            result.counters,
            expect_json=True,
            headers=headers,
            params=params,
        )
        if not isinstance(payload, dict):
            LOGGER.warning("Sofascore 페이지 %d 조회 실패 -> 다음 단계 진행", page + 1)
            break

        rows = payload.get("results")
        if not isinstance(rows, list) or not rows:
            if page == 0:
                result.error = f"Sofascore results 비어 있음 (응답 키: {list(payload.keys())})"
                LOGGER.warning(result.error)
            break

        for row in rows:
            if not isinstance(row, dict):
                continue
            player = row.get("player") or {}
            team = row.get("team") or {}
            pid = str(player.get("id", ""))
            name = str(player.get("name", "")).strip()
            if not pid or not name or pid in seen_ids:
                continue
            seen_ids.add(pid)

            birth_year: int | None = None
            age: int | None = None
            dob_ts = player.get("dateOfBirthTimestamp")
            if isinstance(dob_ts, (int, float)):
                try:
                    birth_year = datetime.fromtimestamp(dob_ts, tz=timezone.utc).year
                    if year_num:
                        age = year_num - birth_year
                except (OSError, ValueError):
                    pass

            rec: dict[str, Any] = {
                "source": "sofascore",
                "source_id": pid,
                "name": name,
                "short_name": str(player.get("shortName", "")).strip(),
                "team": str(team.get("name", "")).strip(),
                "position": str(player.get("position", "")).strip(),
                "nationality": str((player.get("country") or {}).get("name", "")).strip(),
                "birth_year": birth_year,
                "age": age,
            }
            for field_name in CONFIG["SOFASCORE_FIELDS"]:
                key = "minutes" if field_name == "minutesPlayed" else camel_to_snake(field_name)
                rec[key] = to_float(row.get(field_name))
            result.records.append(rec)

        total_pages = to_int(payload.get("pages")) or 0
        if len(rows) < limit or (total_pages and page + 1 >= total_pages):
            break
        offset += limit

    result.output_path = save_cleaned_source("sofascore", league_key, season_display, result.records)
    return result


# ===========================================================================
# 2B. FotMob 수집 함수 (--action-source fotmob 선택 시)
# ===========================================================================
def _pick_fotmob_season(league_data: dict[str, Any], start_year: str) -> str | None:
    all_seasons = league_data.get("allAvailableSeasons")
    if isinstance(all_seasons, list):
        for candidate in season_label_variants(start_year):
            for s in all_seasons:
                if candidate in str(s):
                    return str(s)
        if all_seasons:
            LOGGER.warning("FotMob 시즌 '%s' 미발견. 최근 시즌: %s", start_year, all_seasons[:5])
            return None
    details = league_data.get("details") or {}
    return details.get("selectedSeason")


def collect_fotmob(
    client: CachedHttpClient,
    league_key: str,
    league_cfg: dict[str, Any],
    season_path: str,
    season_display: str,
    start_year: str,
) -> SourceResult:
    """FotMob: 패스, 파이널 서드 패스, 드리블, 태클, 인터셉트, 걷어내기, 경합, 평점 수집."""
    result = SourceResult(source="fotmob")
    fid = league_cfg["fotmob_league_id"]
    cache_dir = Path(CONFIG["RAW_DIR"]) / season_path / league_key / "fotmob"
    headers = {**CONFIG["JSON_HEADERS"], "Referer": "https://www.fotmob.com/"}

    league_url = "https://www.fotmob.com/api/data/leagues"
    league_data = client.fetch(
        league_url,
        cache_dir / "league.json",
        result.counters,
        expect_json=True,
        headers=headers,
        params={"id": fid},
    )
    if not isinstance(league_data, dict):
        result.error = "FotMob 리그 정보 조회 실패"
        LOGGER.error(result.error)
        return result

    fm_season = _pick_fotmob_season(league_data, start_year)
    if not fm_season:
        result.error = f"FotMob에서 {season_display} 시즌 문자열을 찾지 못함"
        LOGGER.error(result.error)
        return result
    LOGGER.info("FotMob 시즌 확인: %s", fm_season)

    by_id: dict[str, dict[str, Any]] = {}
    deep_url = "https://www.fotmob.com/api/data/leagueseasondeepstats"

    for stat_key in CONFIG["FOTMOB_STATS"]:
        payload = client.fetch(
            deep_url,
            cache_dir / f"stat_{stat_key}.json",
            result.counters,
            expect_json=True,
            headers=headers,
            params={"id": fid, "season": fm_season, "type": "players", "stat": stat_key},
        )
        if not isinstance(payload, dict):
            LOGGER.warning("FotMob 지표 '%s' 건너뜀", stat_key)
            continue
        rows = payload.get("statsData")
        if not isinstance(rows, list):
            LOGGER.warning("FotMob 지표 '%s' 구조 변경 감지 (statsData 없음)", stat_key)
            continue

        for row in rows:
            if not isinstance(row, dict):
                continue
            pid = str(row.get("id", ""))
            if not pid:
                continue
            entry = by_id.setdefault(
                pid,
                {
                    "source": "fotmob",
                    "source_id": pid,
                    "name": str(row.get("name", "")).strip(),
                    "team": str(row.get("teamName", "")).strip(),
                    "minutes": to_float(row.get("minutesPlayed")),
                },
            )
            if not entry["team"] and row.get("teamName"):
                entry["team"] = str(row.get("teamName")).strip()
            if entry["minutes"] is None and row.get("minutesPlayed") is not None:
                entry["minutes"] = to_float(row.get("minutesPlayed"))
            val = row.get("statValue")
            if isinstance(val, dict):
                val = val.get("value")
            entry[stat_key] = to_float(val)

    result.records = [p for p in by_id.values() if p.get("name")]
    result.output_path = save_cleaned_source("fotmob", league_key, season_display, result.records)
    return result


# ===========================================================================
# 3. Transfermarkt 수집 함수
# ===========================================================================
def _parse_tm_value_eur(text: str) -> float | None:
    if not text:
        return None
    s = text.strip().lower().replace(",", ".").replace("€", "").replace("eur", "").strip()
    if s in ("", "-", "n/a"):
        return None
    mult = 1.0
    if s.endswith("bn"):
        mult = 1_000_000_000.0
        s = s[:-2].strip()
    elif s.endswith("m") or s.endswith("mio.") or s.endswith("mio"):
        mult = 1_000_000.0
        s = re.sub(r"(mio\.?|m)$", "", s).strip()
    elif s.endswith("k") or s.endswith("th."):
        mult = 1_000.0
        s = re.sub(r"(th\.?|k)$", "", s).strip()
    m = re.search(r"[\d.]+", s)
    return float(m.group(0)) * mult if m else None


def _parse_tm_dob_age(text: str) -> tuple[str | None, int | None, int | None]:
    if not text:
        return None, None, None
    clean = " ".join(text.split())
    age_m = re.search(r"\((\d{2})\)", clean)
    year_m = re.search(r"\b(19\d{2}|20\d{2})\b", clean)
    dob_raw = re.sub(r"\s*\(\d{2}\)\s*", "", clean).strip() or None
    return dob_raw, (int(year_m.group(1)) if year_m else None), (int(age_m.group(1)) if age_m else None)


def _extract_tm_clubs(html: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table.items")
    if not table:
        return []
    clubs: list[dict[str, str]] = []
    seen: set[str] = set()
    for link in table.select("td.hauptlink a[href*='/verein/']"):
        href = link.get("href", "")
        name = link.get_text(strip=True)
        m = re.search(r"/verein/(\d+)", href)
        if not m or not name or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        slug_m = re.search(r"^/([^/]+)/", href)
        clubs.append(
            {
                "club_id": m.group(1),
                "name": name,
                "slug": slug_m.group(1) if slug_m else "club",
            }
        )
    return clubs


def _extract_tm_secondary_positions(profile_html: str) -> tuple[str | None, list[str]]:
    """선수 프로필 페이지에서 주 포지션 및 부 포지션 추출."""
    soup = BeautifulSoup(profile_html, "lxml")
    main_pos: str | None = None
    secondary: list[str] = []

    main_el = soup.select_one("div.detail-position__box dd.detail-position__position") or soup.select_one(
        "div.detail-position__position"
    )
    if main_el:
        main_pos = " ".join(main_el.get_text(" ", strip=True).split())

    for el in soup.select("div.detail-position__inner-box dd.detail-position__position, div.detail-position__inner-box dd"):
        txt = " ".join(el.get_text(" ", strip=True).split())
        if txt and txt != main_pos and txt not in secondary:
            secondary.append(txt)
    return main_pos, secondary


def _extract_tm_squad(html: str, club_name: str, club_id: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table.items")
    if not table:
        LOGGER.warning("Transfermarkt 스쿼드 테이블 없음: %s", club_name)
        return []
    tbody = table.find("tbody") or table
    players: list[dict[str, Any]] = []

    for row in tbody.find_all("tr", recursive=False):
        try:
            link = row.select_one("td.hauptlink a[href*='/profil/spieler/']")
            if not link:
                continue
            name = " ".join(link.get_text(" ", strip=True).split())
            href = link.get("href", "")
            pid_m = re.search(r"/spieler/(\d+)", href)
            if not name or not pid_m:
                continue
            pid = pid_m.group(1)

            main_position = ""
            inline_rows = row.select("table.inline-table tr")
            if len(inline_rows) >= 2:
                main_position = " ".join(inline_rows[1].get_text(" ", strip=True).split())

            dob_raw, birth_year, age = None, None, None
            for td in row.select("td.zentriert"):
                txt = td.get_text(" ", strip=True)
                if re.search(r"\(\d{2}\)", txt):
                    dob_raw, birth_year, age = _parse_tm_dob_age(txt)
                    break

            nat_imgs = row.select("img.flaggenrahmen")
            nationality = nat_imgs[0].get("title", "").strip() if nat_imgs else ""

            val_el = row.select_one("td.rechts.hauptlink")
            value_eur = _parse_tm_value_eur(val_el.get_text(" ", strip=True)) if val_el else None

            num_el = row.select_one("div.rn_nummer")
            shirt_number = to_int(num_el.get_text(strip=True)) if num_el else None

            players.append(
                {
                    "source": "transfermarkt",
                    "source_id": pid,
                    "name": name,
                    "team": club_name,
                    "club_id": club_id,
                    "main_position": main_position,
                    "secondary_positions": [],
                    "age": age,
                    "birth_year": birth_year,
                    "dob": dob_raw,
                    "nationality": nationality,
                    "market_value_eur": value_eur,
                    "shirt_number": shirt_number,
                    "profile_url": urljoin("https://www.transfermarkt.com", href),
                }
            )
        except Exception as exc:
            LOGGER.warning("Transfermarkt 선수 행 파싱 스킵 (%s): %s", club_name, exc)
    return players


def _parse_tm_minutes(text: str) -> int | None:
    """'1.430'' 또는 '95'' -> 정수 분(minute)."""
    if not text:
        return None
    s = text.strip().replace("'", "").replace("’", "").replace(".", "").replace(",", "").strip()
    m = re.search(r"\d+", s)
    return int(m.group(0)) if m else None


def _tm_max_pages(soup: BeautifulSoup) -> int:
    pages = [1]
    for a in soup.select("ul.tm-pagination li a"):
        txt = a.get_text(strip=True)
        if txt.isdigit():
            pages.append(int(txt))
    return max(pages)


def _tm_row_player_id(tr: Any) -> str:
    link = tr.select_one("td.hauptlink a[href*='/profil/spieler/'], a[href*='/profil/spieler/']")
    if not link:
        return ""
    m = re.search(r"/spieler/(\d+)", link.get("href", ""))
    return m.group(1) if m else ""


def _parse_tm_torschuetzen_page(html: str) -> tuple[list[dict[str, Any]], int]:
    """득점 순위표: appearances, assists, penalties, minutes, minutes_per_goal, goals_per_match, goals."""
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table.items")
    if not table:
        return [], 1
    rows: list[dict[str, Any]] = []
    for tr in (table.find("tbody") or table).find_all("tr", recursive=False):
        pid = _tm_row_player_id(tr)
        tds = tr.find_all("td", recursive=False)
        if not pid or len(tds) < 12:
            continue
        vals = [td.get_text(" ", strip=True) for td in tds]
        goals = to_int(vals[11]) or 0
        penalties = to_int(vals[7]) or 0
        rows.append(
            {
                "source_id": pid,
                "appearances": to_int(vals[5]),
                "assists": to_int(vals[6]),
                "penalties": penalties,
                "minutes": _parse_tm_minutes(vals[8]),
                "minutes_per_goal": _parse_tm_minutes(vals[9]),
                "goals_per_match": to_float(vals[10]),
                "goals": goals,
                "npg": max(0, goals - penalties),
            }
        )
    return rows, _tm_max_pages(soup)


def _parse_tm_scorerliste_page(html: str) -> tuple[list[dict[str, Any]], int]:
    """공격포인트(G+A) 순위표: appearances, sub_on, sub_off, goals, assists, ga_points."""
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table.items")
    if not table:
        return [], 1
    rows: list[dict[str, Any]] = []
    for tr in (table.find("tbody") or table).find_all("tr", recursive=False):
        pid = _tm_row_player_id(tr)
        tds = tr.find_all("td", recursive=False)
        if not pid or len(tds) < 11:
            continue
        vals = [td.get_text(" ", strip=True) for td in tds]
        rows.append(
            {
                "source_id": pid,
                "appearances": to_int(vals[5]),
                "sub_on": to_int(vals[6]),
                "sub_off": to_int(vals[7]),
                "goals": to_int(vals[8]),
                "assists": to_int(vals[9]),
                "ga_points": to_int(vals[10]),
            }
        )
    return rows, _tm_max_pages(soup)


def _parse_tm_fairness_page(html: str) -> tuple[list[dict[str, Any]], int]:
    """카드/징계 순위표: appearances, yellow_cards, second_yellow_cards, red_cards, cards_per_match."""
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table.items")
    if not table:
        return [], 1
    rows: list[dict[str, Any]] = []
    for tr in (table.find("tbody") or table).find_all("tr", recursive=False):
        pid = _tm_row_player_id(tr)
        tds = tr.find_all("td", recursive=False)
        if not pid or len(tds) < 12:
            continue
        vals = [td.get_text(" ", strip=True) for td in tds]
        rows.append(
            {
                "source_id": pid,
                "appearances": to_int(vals[4]),
                "yellow_cards": to_int(vals[6]) or 0,
                "second_yellow_cards": to_int(vals[7]) or 0,
                "red_cards": to_int(vals[8]) or 0,
                "cards_per_match": to_float(vals[11]),
            }
        )
    return rows, _tm_max_pages(soup)


def _parse_tm_cleansheet_page(html: str) -> tuple[list[dict[str, Any]], int]:
    """골키퍼 클린시트 순위표."""
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table.items")
    if not table:
        return [], 1
    rows: list[dict[str, Any]] = []
    for tr in (table.find("tbody") or table).find_all("tr", recursive=False):
        pid = _tm_row_player_id(tr)
        tds = tr.find_all("td", recursive=False)
        if not pid or len(tds) < 9:
            continue
        vals = [td.get_text(" ", strip=True) for td in tds]
        pct_m = re.search(r"[\d.]+", vals[8].replace(",", "."))
        rows.append(
            {
                "source_id": pid,
                "appearances": to_int(vals[3]),
                "clean_sheets": to_int(vals[4]),
                "goals_conceded": to_int(vals[5]),
                "minutes": _parse_tm_minutes(vals[6]),
                "mins_per_conceded": _parse_tm_minutes(vals[7]),
                "clean_sheet_pct": float(pct_m.group(0)) if pct_m else None,
            }
        )
    return rows, _tm_max_pages(soup)


def _collect_tm_stat_table(
    client: CachedHttpClient,
    cache_dir: Path,
    counters: RunCounters,
    base_url: str,
    prefix: str,
    parser_fn: Any,
    max_pages_cap: int = 12,
) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    page = 1
    total_pages = 1
    while page <= min(total_pages, max_pages_cap):
        url = f"{base_url}/page/{page}" if page > 1 else base_url
        html = client.fetch(url, cache_dir / f"{prefix}_p{page:02d}.json", counters, expect_json=False)
        if not isinstance(html, str):
            break
        rows, detected_pages = parser_fn(html)
        if page == 1:
            total_pages = detected_pages
        if not rows:
            break
        collected.extend(rows)
        page += 1
    return collected


def collect_transfermarkt(
    client: CachedHttpClient,
    league_key: str,
    league_cfg: dict[str, Any],
    season_path: str,
    season_display: str,
    start_year: str,
    *,
    fetch_profiles: bool = False,
    fetch_stats: bool = True,
    save_output: bool = True,
) -> SourceResult:
    """Transfermarkt: 스쿼드(시장가치/나이/포지션/국적) + 리그 시즌 기록(골/도움/출전시간/카드/클린시트) 수집."""
    result = SourceResult(source="transfermarkt")
    slug = league_cfg["transfermarkt_slug"]
    code = league_cfg["transfermarkt_code"]
    cache_dir = Path(CONFIG["RAW_DIR"]) / season_path / league_key / "transfermarkt"

    league_url = (
        f"https://www.transfermarkt.com/{slug}/startseite/wettbewerb/{code}/plus/?saison_id={start_year}"
    )
    league_html = client.fetch(
        league_url,
        cache_dir / "league_overview.json",
        result.counters,
        expect_json=False,
    )
    if not isinstance(league_html, str):
        result.error = "Transfermarkt 리그 개요 페이지 조회 실패"
        LOGGER.error(result.error)
        return result

    clubs = _extract_tm_clubs(league_html)
    if not clubs:
        result.error = "Transfermarkt 구단 목록 추출 실패 (HTML 구조 변경 가능)"
        LOGGER.error(result.error)
        return result

    by_id: dict[str, dict[str, Any]] = {}
    for idx, club in enumerate(clubs, 1):
        club_url = (
            f"https://www.transfermarkt.com/{club['slug']}/kader/verein/"
            f"{club['club_id']}/saison_id/{start_year}/plus/1"
        )
        html = client.fetch(
            club_url,
            cache_dir / f"club_{club['club_id']}.json",
            result.counters,
            expect_json=False,
        )
        if not isinstance(html, str):
            LOGGER.warning("[%d/%d] 구단 스쿼드 스킵: %s", idx, len(clubs), club["name"])
            continue

        squad = _extract_tm_squad(html, club["name"], club["club_id"])
        for p in squad:
            pid = p["source_id"]
            if pid in by_id:
                continue
            p["league"] = league_key
            if fetch_profiles and p.get("profile_url"):
                p_html = client.fetch(
                    p["profile_url"],
                    cache_dir / "profiles" / f"player_{pid}.json",
                    result.counters,
                    expect_json=False,
                )
                if isinstance(p_html, str):
                    mp, sec = _extract_tm_secondary_positions(p_html)
                    if mp:
                        p["main_position"] = mp
                    p["secondary_positions"] = sec
            by_id[pid] = p
        LOGGER.info("[%d/%d] Transfermarkt %s %s: 누적 %d명", idx, len(clubs), league_key, club["name"], len(by_id))

    # 리그 시즌 기록 테이블 결합 (득점/도움/출전시간/카드/클린시트)
    if fetch_stats:
        stat_tables = [
            (
                "stats_scorers",
                f"https://www.transfermarkt.com/{slug}/torschuetzenliste/wettbewerb/{code}/saison_id/{start_year}/plus/1",
                _parse_tm_torschuetzen_page,
                10,
            ),
            (
                "stats_ga",
                f"https://www.transfermarkt.com/{slug}/scorerliste/wettbewerb/{code}/saison_id/{start_year}/plus/1",
                _parse_tm_scorerliste_page,
                10,
            ),
            (
                "stats_cards",
                f"https://www.transfermarkt.com/{slug}/suenderkartei/wettbewerb/{code}/saison_id/{start_year}/plus/1",
                _parse_tm_fairness_page,
                10,
            ),
            (
                "stats_gk",
                f"https://www.transfermarkt.com/{slug}/weisseweste/wettbewerb/{code}/saison_id/{start_year}/plus/1",
                _parse_tm_cleansheet_page,
                3,
            ),
        ]
        for prefix, url, parser_fn, cap in stat_tables:
            stat_rows = _collect_tm_stat_table(
                client, cache_dir, result.counters, url, prefix, parser_fn, max_pages_cap=cap
            )
            matched_cnt = 0
            for sr in stat_rows:
                pid = sr.get("source_id", "")
                if pid not in by_id:
                    continue
                target = by_id[pid]
                for k, v in sr.items():
                    if k == "source_id" or v is None:
                        continue
                    # appearances는 더 큰 값 보존, minutes는 이미 있으면 유지
                    if k == "appearances":
                        prev = target.get("appearances") or 0
                        target[k] = max(prev, v)
                    elif k == "minutes" and target.get("minutes"):
                        continue
                    else:
                        target[k] = v
                matched_cnt += 1
            LOGGER.info("Transfermarkt %s [%s]: %d건 파싱 -> %d명 결합", league_key, prefix, len(stat_rows), matched_cnt)

    result.records = list(by_id.values())
    if save_output:
        result.output_path = save_cleaned_source("transfermarkt", league_key, season_display, result.records)
    return result


# ===========================================================================
# CLI 진입점 및 오케스트레이터
# ===========================================================================
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="축구 스카우팅 원천 데이터 수집기")
    parser.add_argument(
        "--league",
        default=CONFIG["DEFAULT_LEAGUE"],
        choices=list(CONFIG["LEAGUES"].keys()),
        help=f"수집 대상 리그 (기본: {CONFIG['DEFAULT_LEAGUE']})",
    )
    parser.add_argument(
        "--season",
        default=CONFIG["DEFAULT_SEASON"],
        help=f"대상 시즌 (예: 2026/27 또는 2026, 기본: {CONFIG['DEFAULT_SEASON']})",
    )
    parser.add_argument(
        "--action-source",
        default=CONFIG["ACTION_SOURCE"],
        choices=["sofascore", "fotmob"],
        help=f"세부 액션 데이터 출처 (기본: {CONFIG['ACTION_SOURCE']})",
    )
    parser.add_argument(
        "--sources",
        default="",
        help="실행할 출처 쉼표 구분 (예: understat,sofascore,transfermarkt,pitchapi)",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="raw/ 캐시 파일을 무시하고 강제로 다시 요청",
    )
    parser.add_argument(
        "--leagues",
        default="",
        help="여러 리그를 한 번에 수집 (쉼표 구분, 예: EPL,EREDIVISIE,LIGA_PORTUGAL,JUPILER_PRO)",
    )
    parser.add_argument(
        "--probe-pitchapi",
        action="store_true",
        help="PitchAPI의 첫 완료 경기만 조회해 고급 선수 데이터 유무 확인 (저장하지 않음)",
    )
    parser.add_argument(
        "--no-tm-stats",
        action="store_true",
        help="Transfermarkt 리그 시즌 기록표(골/도움/출전시간/카드/클린시트) 수집 생략",
    )
    parser.add_argument(
        "--list-leagues",
        action="store_true",
        help="설정된 전체 리그 키·이름·코드 목록 출력 후 종료",
    )
    parser.add_argument(
        "--tm-profiles",
        action="store_true",
        help="Transfermarkt 개별 프로필 페이지를 추가 조회해 부 포지션까지 수집 (요청 수 증가)",
    )
    return parser.parse_args()


def print_summary(results: list[SourceResult], league_key: str, season_display: str) -> None:
    total = RunCounters()
    print("\n" + "=" * 72)
    print(f"수집 결과 요약 | 리그={league_key} | 시즌={season_display}")
    print("-" * 72)
    print(f"{'출처':<15} {'성공':>6} {'건너뜀':>8} {'실패':>6} {'저장선수':>9}  출력파일")
    print("-" * 72)
    for r in results:
        total.add(r.counters)
        if r.output_path:
            out = _display_path(r.output_path)
        elif r.records:
            out = "(다중 리그 합본 저장)"
        else:
            out = f"(실패: {r.error or '오류'})"
        print(
            f"{r.source:<15} {r.counters.succeeded:>6} {r.counters.skipped:>8} "
            f"{r.counters.failed:>6} {len(r.records):>9}  {out}"
        )
    print("-" * 72)
    print(f"{'합계':<15} {total.succeeded:>6} {total.skipped:>8} {total.failed:>6}")
    print("=" * 72)


def main() -> int:
    setup_logging(Path(CONFIG["LOG_FILE"]))
    args = parse_args()

    if args.list_leagues:
        print(f"{'리그 키':<16} {'이름':<34} {'TM':<6} {'US':<12} {'SS':<7} {'FM'}")
        print("-" * 86)
        for key, cfg in CONFIG["LEAGUES"].items():
            print(
                f"{key:<16} {cfg['display_name']:<34} "
                f"{cfg['transfermarkt_code']:<6} {str(cfg.get('understat_slug') or '-'):<12} "
                f"{str(cfg.get('sofascore_tournament_id') or '-'):<7} {cfg.get('fotmob_league_id') or '-'}"
            )
        return 0

    if args.leagues.strip():
        league_keys = [lk.strip().upper() for lk in args.leagues.split(",") if lk.strip()]
        invalid = [lk for lk in league_keys if lk not in CONFIG["LEAGUES"]]
        if invalid:
            LOGGER.error("알 수 없는 리그 키: %s (--list-leagues로 확인)", invalid)
            return 1
    else:
        league_keys = [args.league]

    season_display, season_path, start_year = normalize_season(args.season)

    if args.sources.strip():
        sources = [s.strip().lower() for s in args.sources.split(",") if s.strip()]
    else:
        sources = ["understat", args.action_source, "transfermarkt"]

    if args.probe_pitchapi and sources != ["pitchapi"]:
        LOGGER.error("--probe-pitchapi는 --sources pitchapi와 함께만 사용할 수 있습니다.")
        return 1

    pitchapi_api_key = os.environ.get("PITCHAPI_API_KEY", "").strip()
    if "pitchapi" in sources and not pitchapi_api_key:
        LOGGER.error("PitchAPI 수집에는 PITCHAPI_API_KEY 환경 변수가 필요합니다.")
        return 1

    LOGGER.info(
        "수집 시작 | 리그=%s | 시즌=%s (경로:%s) | 출처=%s | refresh=%s",
        ",".join(league_keys),
        season_display,
        season_path,
        ",".join(sources),
        args.refresh,
    )

    client = CachedHttpClient(refresh=args.refresh)
    pitchapi_client: CachedHttpClient | None = None
    if "pitchapi" in sources:
        pitchapi_client = CachedHttpClient(refresh=args.refresh)
        pitchapi_client.delay_min = 0.15
        pitchapi_client.delay_max = 0.15

    results: list[SourceResult] = []
    combined_by_source: dict[str, list[dict[str, Any]]] = {}
    multi_mode = len(league_keys) > 1

    for league_key in league_keys:
        league_cfg = CONFIG["LEAGUES"][league_key]
        dispatch = {
            "understat": lambda lk=league_key, lc=league_cfg: collect_understat(client, lk, lc, season_path, season_display, start_year),
            "sofascore": lambda lk=league_key, lc=league_cfg: collect_sofascore(client, lk, lc, season_path, season_display, start_year),
            "fotmob": lambda lk=league_key, lc=league_cfg: collect_fotmob(client, lk, lc, season_path, season_display, start_year),
            "transfermarkt": lambda lk=league_key, lc=league_cfg: collect_transfermarkt(
                client,
                lk,
                lc,
                season_path,
                season_display,
                start_year,
                fetch_profiles=args.tm_profiles,
                fetch_stats=not args.no_tm_stats,
                save_output=not multi_mode,
            ),
        }
        if pitchapi_api_key:
            def run_pitchapi(
                lk: str = league_key,
                key: str = pitchapi_api_key,
                pc: CachedHttpClient | None = pitchapi_client,
            ) -> SourceResult:
                assert pc is not None
                return collect_pitchapi(
                    pc,
                    lk,
                    season_path,
                    season_display,
                    start_year,
                    key,
                    save_output=not multi_mode and not args.probe_pitchapi,
                    probe_only=args.probe_pitchapi,
                )

            dispatch["pitchapi"] = run_pitchapi

        for src in sources:
            if src not in dispatch:
                LOGGER.warning("알 수 없는 출처 무시: %s", src)
                continue
            try:
                res = dispatch[src]()
            except Exception as exc:
                LOGGER.exception("출처 '%s'(%s) 수집 중 예기치 않은 예외: %s", src, league_key, exc)
                res = SourceResult(source=src, error=str(exc))
                res.counters.failed += 1
            if multi_mode and res.records:
                for rec in res.records:
                    rec.setdefault("league", league_key)
                combined_by_source.setdefault(src, []).extend(res.records)
                res.source = f"{src}:{league_key}"
            results.append(res)

    if multi_mode:
        league_label = ",".join(league_keys)
        for src, recs in combined_by_source.items():
            out_path = save_cleaned_source(src, league_label, season_display, recs)
            LOGGER.info("다중 리그 합본 저장: %s (%d명)", _display_path(out_path), len(recs))

    print_summary(results, ",".join(league_keys), season_display)
    LOGGER.info("로그 파일: %s", _display_path(Path(CONFIG["LOG_FILE"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
