"""축구 스카우팅 파이프라인 공통 설정.

리그·시즌·수집 출처·딜레이·팀명 매핑을 한곳에서 관리한다.
라리가·분데스리가·세리에A·리그1 추가 시 LEAGUES 딕셔너리에서
주석 해제하거나 새 리그를 선택해 실행하면 된다.
"""

from __future__ import annotations

from pathlib import Path

# ---------------------------------------------------------------------------
# 경로 설정
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
RAW_DIR = BASE_DIR / "raw"
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"

MANUAL_MAP_PATH = DATA_DIR / "manual_map.json"
UNMATCHED_REPORT_PATH = DATA_DIR / "unmatched_report.json"
MERGED_JSON_PATH = DATA_DIR / "players_merged.json"
MERGED_CSV_PATH = DATA_DIR / "players_merged.csv"
DASHBOARD_HTML_PATH = BASE_DIR / "index.html"
LOG_FILE_PATH = LOGS_DIR / "pipeline.log"

# ---------------------------------------------------------------------------
# 기본 수집 대상 설정 (2026/27 시즌 = 시작연도 2026)
# ---------------------------------------------------------------------------
DEFAULT_LEAGUE = "EPL"
DEFAULT_SEASON = "2026"  # 2026/27 시즌

# 세부 액션 데이터 출처 선택: "sofascore" 또는 "fotmob"
ACTION_SOURCE = "sofascore"

# 요청 안정성 설정 (초 단위 랜덤 딜레이)
REQUEST_DELAY_MIN = 1.8
REQUEST_DELAY_MAX = 4.2
REQUEST_TIMEOUT = 25
MAX_RETRIES = 2

# 캐시 유효 시간 (시간 단위, None이면 캐시 파일이 있으면 항상 재사용)
CACHE_MAX_AGE_HOURS: float | None = None

# 공통 브라우저 유사 HTTP 헤더 (표준 공개 페이지 접근용)
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,ko;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

JSON_HEADERS = {
    "User-Agent": DEFAULT_HEADERS["User-Agent"],
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "application/json, text/plain, */*",
    "Cache-Control": "no-cache",
}

# ---------------------------------------------------------------------------
# 리그 설정 (5대 리그 + 유럽 주요 스카우팅 리그 + 미주/아시아 리그)
# ---------------------------------------------------------------------------
LEAGUES: dict[str, dict] = {
    "EPL": {
        "display_name": "Premier League (England)",
        "understat_slug": "EPL",
        "sofascore_tournament_id": 17,
        "fotmob_league_id": 47,
        "transfermarkt_slug": "premier-league",
        "transfermarkt_code": "GB1",
        "enabled": True,
    },
    "LA_LIGA": {
        "display_name": "La Liga (Spain)",
        "understat_slug": "La_liga",
        "sofascore_tournament_id": 8,
        "fotmob_league_id": 87,
        "transfermarkt_slug": "laliga",
        "transfermarkt_code": "ES1",
        "enabled": False,
    },
    "BUNDESLIGA": {
        "display_name": "Bundesliga (Germany)",
        "understat_slug": "Bundesliga",
        "sofascore_tournament_id": 35,
        "fotmob_league_id": 54,
        "transfermarkt_slug": "bundesliga",
        "transfermarkt_code": "L1",
        "enabled": False,
    },
    "SERIE_A": {
        "display_name": "Serie A (Italy)",
        "understat_slug": "Serie_A",
        "sofascore_tournament_id": 23,
        "fotmob_league_id": 55,
        "transfermarkt_slug": "serie-a",
        "transfermarkt_code": "IT1",
        "enabled": False,
    },
    "LIGUE_1": {
        "display_name": "Ligue 1 (France)",
        "understat_slug": "Ligue_1",
        "sofascore_tournament_id": 34,
        "fotmob_league_id": 53,
        "transfermarkt_slug": "ligue-1",
        "transfermarkt_code": "FR1",
        "enabled": False,
    },
    "EREDIVISIE": {
        "display_name": "Eredivisie (Netherlands)",
        "understat_slug": None,
        "sofascore_tournament_id": 37,
        "fotmob_league_id": 57,
        "transfermarkt_slug": "eredivisie",
        "transfermarkt_code": "NL1",
        "enabled": False,
    },
    "LIGA_PORTUGAL": {
        "display_name": "Liga Portugal (Portugal)",
        "understat_slug": None,
        "sofascore_tournament_id": 238,
        "fotmob_league_id": 61,
        "transfermarkt_slug": "liga-portugal",
        "transfermarkt_code": "PO1",
        "enabled": False,
    },
    "JUPILER_PRO": {
        "display_name": "Jupiler Pro League (Belgium)",
        "understat_slug": None,
        "sofascore_tournament_id": 38,
        "fotmob_league_id": 45,
        "transfermarkt_slug": "jupiler-pro-league",
        "transfermarkt_code": "BE1",
        "enabled": False,
    },
    "CHAMPIONSHIP": {
        "display_name": "Championship (England 2nd)",
        "understat_slug": None,
        "sofascore_tournament_id": 18,
        "fotmob_league_id": 48,
        "transfermarkt_slug": "championship",
        "transfermarkt_code": "GB2",
        "enabled": False,
    },
    "SUPER_LIG": {
        "display_name": "Süper Lig (Turkey)",
        "understat_slug": None,
        "sofascore_tournament_id": 52,
        "fotmob_league_id": 71,
        "transfermarkt_slug": "super-lig",
        "transfermarkt_code": "TR1",
        "enabled": False,
    },
    "SCOTLAND": {
        "display_name": "Scottish Premiership (Scotland)",
        "understat_slug": None,
        "sofascore_tournament_id": 36,
        "fotmob_league_id": 64,
        "transfermarkt_slug": "scottish-premiership",
        "transfermarkt_code": "SC1",
        "enabled": False,
    },
    "AUSTRIA": {
        "display_name": "Bundesliga (Austria)",
        "understat_slug": None,
        "sofascore_tournament_id": 45,
        "fotmob_league_id": 38,
        "transfermarkt_slug": "bundesliga",
        "transfermarkt_code": "A1",
        "enabled": False,
    },
    "DENMARK": {
        "display_name": "Superligaen (Denmark)",
        "understat_slug": None,
        "sofascore_tournament_id": 39,
        "fotmob_league_id": 46,
        "transfermarkt_slug": "superligaen",
        "transfermarkt_code": "DK1",
        "enabled": False,
    },
    "NORWAY": {
        "display_name": "Eliteserien (Norway)",
        "understat_slug": None,
        "sofascore_tournament_id": 20,
        "fotmob_league_id": 59,
        "transfermarkt_slug": "eliteserien",
        "transfermarkt_code": "NO1",
        "enabled": False,
    },
    "GREECE": {
        "display_name": "Super League (Greece)",
        "understat_slug": None,
        "sofascore_tournament_id": 185,
        "fotmob_league_id": 135,
        "transfermarkt_slug": "super-league-1",
        "transfermarkt_code": "GR1",
        "enabled": False,
    },
    "SWITZERLAND": {
        "display_name": "Super League (Switzerland)",
        "understat_slug": None,
        "sofascore_tournament_id": 215,
        "fotmob_league_id": 69,
        "transfermarkt_slug": "super-league",
        "transfermarkt_code": "C1",
        "enabled": False,
    },
    "BRAZIL": {
        "display_name": "Brasileirão Série A (Brazil)",
        "understat_slug": None,
        "sofascore_tournament_id": 325,
        "fotmob_league_id": 268,
        "transfermarkt_slug": "campeonato-brasileiro-serie-a",
        "transfermarkt_code": "BRA1",
        "enabled": False,
    },
    "MLS": {
        "display_name": "MLS (USA/Canada)",
        "understat_slug": None,
        "sofascore_tournament_id": 242,
        "fotmob_league_id": 130,
        "transfermarkt_slug": "major-league-soccer",
        "transfermarkt_code": "MLS1",
        "enabled": False,
    },
    "K_LEAGUE": {
        "display_name": "K League 1 (South Korea)",
        "understat_slug": None,
        "sofascore_tournament_id": 410,
        "fotmob_league_id": 9080,
        "transfermarkt_slug": "k-league-1",
        "transfermarkt_code": "RSK1",
        "enabled": False,
    },
    "J1_LEAGUE": {
        "display_name": "J1 League (Japan)",
        "understat_slug": None,
        "sofascore_tournament_id": 196,
        "fotmob_league_id": 126,
        "transfermarkt_slug": "j1-league",
        "transfermarkt_code": "JAP1",
        "enabled": False,
    },
    "SAUDI": {
        "display_name": "Saudi Pro League (Saudi Arabia)",
        "understat_slug": None,
        "sofascore_tournament_id": 955,
        "fotmob_league_id": 536,
        "transfermarkt_slug": "saudi-pro-league",
        "transfermarkt_code": "SA1",
        "enabled": False,
    },
    "MEXICO": {
        "display_name": "Liga MX (Mexico)",
        "understat_slug": None,
        "sofascore_tournament_id": 11621,
        "fotmob_league_id": 230,
        "transfermarkt_slug": "liga-mx-apertura",
        "transfermarkt_code": "MEX1",
        "enabled": False,
    },
}

# ---------------------------------------------------------------------------
# Sofascore 시즌 통계 요청 필드 목록
# ---------------------------------------------------------------------------
SOFASCORE_STAT_FIELDS = [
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
    "accuratePassesPercentage",
    "totalPasses",
    "accurateLongBalls",
    "accurateLongBallsPercentage",
    "accurateCrosses",
    "successfulDribbles",
    "successfulDribblesPercentage",
    "totalContest",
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
]

# ---------------------------------------------------------------------------
# FotMob deep stats 요청 지표 목록 (ACTION_SOURCE = "fotmob" 시 사용)
# ---------------------------------------------------------------------------
FOTMOB_STAT_KEYS = [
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
    "won_contest",
    "won_tackle",
    "interception",
    "effective_clearance",
    "duel_won",
    "aerial_won",
    "fouls",
    "was_fouled",
    "yellow_card",
    "red_card",
    "saves",
    "clean_sheet",
]

# ---------------------------------------------------------------------------
# 선수 매칭 임계값 설정
# ---------------------------------------------------------------------------
MATCH_AUTO_THRESHOLD = 82.0        # 자동 매칭 최소 종합 점수 (0~100+)
MATCH_REVIEW_THRESHOLD = 65.0      # 모호/수동검토 리포트 기록 하한
MATCH_AMBIGUITY_MARGIN = 5.0       # 1위와 2위 후보 점수 차가 이 값 미만이면 모호 판정
MATCH_MAX_BIRTH_YEAR_DIFF = 1      # 출생연도 허용 오차 (±1년)

# ---------------------------------------------------------------------------
# 팀명 정규화 매핑 딕셔너리 (소문자/특수문자 제거 전·후 키 모두 지원)
# 새로운 리그 추가 시 여기에 팀 별칭을 추가하면 매칭 정확도가 크게 오른다.
# ---------------------------------------------------------------------------
TEAM_NAME_MAP: dict[str, str] = {
    # Premier League (승격/강등 후보 포함)
    "arsenal": "arsenal",
    "arsenal fc": "arsenal",
    "aston villa": "aston villa",
    "aston villa fc": "aston villa",
    "bournemouth": "bournemouth",
    "afc bournemouth": "bournemouth",
    "brentford": "brentford",
    "brentford fc": "brentford",
    "brighton": "brighton",
    "brighton hove albion": "brighton",
    "brighton and hove albion": "brighton",
    "burnley": "burnley",
    "burnley fc": "burnley",
    "chelsea": "chelsea",
    "chelsea fc": "chelsea",
    "coventry": "coventry city",
    "coventry city": "coventry city",
    "crystal palace": "crystal palace",
    "crystal palace fc": "crystal palace",
    "everton": "everton",
    "everton fc": "everton",
    "fulham": "fulham",
    "fulham fc": "fulham",
    "hull": "hull city",
    "hull city": "hull city",
    "hull city afc": "hull city",
    "ipswich": "ipswich town",
    "ipswich town": "ipswich town",
    "leeds": "leeds united",
    "leeds united": "leeds united",
    "leeds utd": "leeds united",
    "leicester": "leicester city",
    "leicester city": "leicester city",
    "liverpool": "liverpool",
    "liverpool fc": "liverpool",
    "luton": "luton town",
    "luton town": "luton town",
    "man city": "manchester city",
    "manchester city": "manchester city",
    "manchester city fc": "manchester city",
    "man utd": "manchester united",
    "man united": "manchester united",
    "manchester utd": "manchester united",
    "manchester united": "manchester united",
    "manchester united fc": "manchester united",
    "newcastle": "newcastle united",
    "newcastle utd": "newcastle united",
    "newcastle united": "newcastle united",
    "newcastle united fc": "newcastle united",
    "nottm forest": "nottingham forest",
    "nott forest": "nottingham forest",
    "nottingham forest": "nottingham forest",
    "nottingham forest fc": "nottingham forest",
    "sheffield utd": "sheffield united",
    "sheffield united": "sheffield united",
    "southampton": "southampton",
    "southampton fc": "southampton",
    "sunderland": "sunderland",
    "sunderland afc": "sunderland",
    "spurs": "tottenham",
    "tottenham": "tottenham",
    "tottenham hotspur": "tottenham",
    "tottenham hotspur fc": "tottenham",
    "west ham": "west ham",
    "west ham united": "west ham",
    "west ham utd": "west ham",
    "west ham united fc": "west ham",
    "wolves": "wolverhampton",
    "wolverhampton": "wolverhampton",
    "wolverhampton wanderers": "wolverhampton",
    "wolverhampton wanderers fc": "wolverhampton",
    # La Liga 확장 예시
    "athletic club": "athletic bilbao",
    "athletic bilbao": "athletic bilbao",
    "atletico madrid": "atletico madrid",
    "atletico de madrid": "atletico madrid",
    "fc barcelona": "barcelona",
    "barcelona": "barcelona",
    "real betis": "real betis",
    "real betis balompie": "real betis",
    "real madrid": "real madrid",
    "real madrid cf": "real madrid",
    # Bundesliga 확장 예시
    "bayern munich": "bayern munich",
    "fc bayern munich": "bayern munich",
    "bayern munchen": "bayern munich",
    "bayer leverkusen": "bayer leverkusen",
    "bayer 04 leverkusen": "bayer leverkusen",
    "borussia dortmund": "borussia dortmund",
    "dortmund": "borussia dortmund",
    "rb leipzig": "rb leipzig",
    "rasenballsport leipzig": "rb leipzig",
    # Serie A 확장 예시
    "inter": "inter milan",
    "inter milan": "inter milan",
    "internazionale": "inter milan",
    "fc internazionale milano": "inter milan",
    "ac milan": "ac milan",
    "milan": "ac milan",
    "juventus": "juventus",
    "juventus fc": "juventus",
    "napoli": "napoli",
    "ssc napoli": "napoli",
    # Ligue 1 확장 예시
    "psg": "paris saint germain",
    "paris saint germain": "paris saint germain",
    "paris sg": "paris saint germain",
    "olympique marseille": "marseille",
    "marseille": "marseille",
    "olympique lyon": "lyon",
    "lyon": "lyon",
    "olympique lyonnais": "lyon",
}
