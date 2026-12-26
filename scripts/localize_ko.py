"""선수명·팀명 한글화(name_ko, team_ko) 캐시 생성 및 players_merged.json 반영 스크립트.

방식:
  1. 1순위: Wikipedia 공식 langlinks API (en -> ko)로 실제 통용 한국어 표기 조회
     (예: Erling Haaland -> 엘링 홀란, Bruno Fernandes -> 브루누 페르난드스)
     50명 단위 배치 요청으로 550명 기준 약 11~12회 요청만 사용.
  2. 2순위: data/ko_names_cache.json 로컬 캐시 재사용 (오프라인/재실행 시 중복 요청 없음).
  3. 선택 폴백: Go `hangulize` 바이너리가 설치된 경우, 위키백과 미등재 선수 이름을 자동 음차.
     (Python `hangulize` 패키지는 구버전 전용으로 Python 3.11+/3.13에서 지원 중단됨.)

실행 예시:
  python scripts/localize_ko.py --embed-html
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import requests

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
MERGED_JSON = DATA_DIR / "players_merged.json"
CACHE_PATH = DATA_DIR / "ko_names_cache.json"
HTML_PATH = BASE_DIR / "index.html"

HEADERS = {"User-Agent": "BecomeAScout/1.0 (local football scouting tool)"}

# 주요 구단 한국어 표기 (EPL + 확장 리그)
TEAM_KO_MAP: dict[str, str] = {
    "arsenal": "아스널",
    "arsenal fc": "아스널",
    "aston villa": "애스턴 빌라",
    "bournemouth": "본머스",
    "afc bournemouth": "본머스",
    "brentford": "브렌트퍼드",
    "brentford fc": "브렌트퍼드",
    "brighton": "브라이턴",
    "brighton & hove albion": "브라이턴",
    "burnley": "번리",
    "chelsea": "첼시",
    "chelsea fc": "첼시",
    "coventry": "코번트리 시티",
    "coventry city": "코번트리 시티",
    "crystal palace": "크리스털 팰리스",
    "everton": "에버턴",
    "everton fc": "에버턴",
    "fulham": "풀럼",
    "fulham fc": "풀럼",
    "hull": "헐 시티",
    "hull city": "헐 시티",
    "ipswich": "입스위치 타운",
    "ipswich town": "입스위치 타운",
    "leeds": "리즈 유나이티드",
    "leeds united": "리즈 유나이티드",
    "leicester": "레스터 시티",
    "leicester city": "레스터 시티",
    "liverpool": "리버풀",
    "liverpool fc": "리버풀",
    "man city": "맨체스터 시티",
    "manchester city": "맨체스터 시티",
    "man utd": "맨체스터 유나이티드",
    "man united": "맨체스터 유나이티드",
    "manchester united": "맨체스터 유나이티드",
    "newcastle": "뉴캐슬 유나이티드",
    "newcastle united": "뉴캐슬 유나이티드",
    "nott'm forest": "노팅엄 포레스트",
    "nottm forest": "노팅엄 포레스트",
    "nottingham forest": "노팅엄 포레스트",
    "southampton": "사우샘프턴",
    "spurs": "토트넘 홋스퍼",
    "tottenham": "토트넘 홋스퍼",
    "tottenham hotspur": "토트넘 홋스퍼",
    "sunderland": "선덜랜드",
    "sunderland afc": "선덜랜드",
    "west ham": "웨스트햄 유나이티드",
    "west ham united": "웨스트햄 유나이티드",
    "wolves": "울버햄프턴",
    "wolverhampton wanderers": "울버햄프턴",
    # La Liga
    "athletic bilbao": "아틀레틱 빌바오",
    "atlético de madrid": "아틀레티코 마드리드",
    "ca osasuna": "오사수나",
    "celta de vigo": "셀타 비고",
    "deportivo a coruña": "데포르티보 라코루냐",
    "deportivo alavés": "알라베스",
    "elche cf": "엘체",
    "fc barcelona": "바르셀로나",
    "getafe cf": "헤타페",
    "levante ud": "레반테",
    "málaga cf": "말라가",
    "rcd espanyol barcelona": "에스파뇰",
    "racing santander": "라싱 산탄데르",
    "rayo vallecano": "라요 바예카노",
    "real betis balompié": "레알 베티스",
    "real madrid": "레알 마드리드",
    "real sociedad": "레알 소시에다드",
    "sevilla fc": "세비야",
    "valencia cf": "발렌시아",
    "villarreal cf": "비야레알",
    # Bundesliga
    "1.fc köln": "쾰른",
    "1.fc union berlin": "우니온 베를린",
    "1.fsv mainz 05": "마인츠",
    "bayer 04 leverkusen": "바이어 레버쿠젠",
    "borussia dortmund": "보루시아 도르트문트",
    "borussia mönchengladbach": "묀헨글라트바흐",
    "eintracht frankfurt": "아인트라흐트 프랑크푸르트",
    "fc augsburg": "아우크스부르크",
    "fc bayern munich": "바이에른 뮌헨",
    "fc schalke 04": "샬케 04",
    "hamburger sv": "함부르크",
    "rb leipzig": "RB 라이프치히",
    "sc freiburg": "프라이부르크",
    "sc paderborn 07": "파더보른",
    "sv 07 elversberg": "엘버스베르크",
    "sv werder bremen": "베르더 브레멘",
    "tsg 1899 hoffenheim": "호펜하임",
    "vfb stuttgart": "슈투트가르트",
    # Serie A
    "ac milan": "AC 밀란",
    "ac monza": "몬차",
    "acf fiorentina": "피오렌티나",
    "as roma": "AS 로마",
    "atalanta bc": "아탈란타",
    "bologna fc 1909": "볼로냐",
    "cagliari calcio": "칼리아리",
    "como 1907": "코모",
    "frosinone calcio": "프로시노네",
    "genoa cfc": "제노아",
    "inter milan": "인테르",
    "juventus fc": "유벤투스",
    "parma calcio 1913": "파르마",
    "ss lazio": "라치오",
    "ssc napoli": "나폴리",
    "torino fc": "토리노",
    "us lecce": "레체",
    "us sassuolo": "사수올로",
    "udinese calcio": "우디네세",
    "venezia fc": "베네치아",
    # Ligue 1
    "aj auxerre": "오세르",
    "as monaco": "AS 모나코",
    "angers sco": "앙제",
    "estac troyes": "트루아",
    "fc lorient": "로리앙",
    "fc toulouse": "툴루즈",
    "losc lille": "릴",
    "le havre ac": "르아브르",
    "le mans fc": "르망",
    "ogc nice": "니스",
    "olympique lyon": "올랭피크 리옹",
    "olympique marseille": "올랭피크 마르세유",
    "paris fc": "파리 FC",
    "paris saint-germain": "파리 생제르맹",
    "rc lens": "랑스",
    "rc strasbourg alsace": "스트라스부르",
    "stade brestois 29": "브레스트",
    "stade rennais fc": "스타드 렌",
}

NAT_TO_HANGULIZE_LANG = {
    "norway": "nor",
    "spain": "spa",
    "portugal": "por",
    "france": "fra",
    "germany": "deu",
    "italy": "ita",
    "netherlands": "nld",
    "sweden": "swe",
    "denmark": "dan",
    "turkey": "tur",
    "poland": "pol",
    "czech republic": "ces",
    "croatia": "hrv",
    "serbia": "srp",
    "russia": "rus",
    "ukraine": "ukr",
    "brazil": "por",
    "argentina": "spa",
    "japan": "jpn",
}


def clean_ko_title(title: str) -> str:
    return re.sub(r"\s*\(.*?\)\s*$", "", title).strip()


def fetch_wiki_ko_batch(names: list[str], session: requests.Session) -> dict[str, str]:
    """영문 위키백과 langlinks API로 최대 50개 이름의 한국어 표기를 한 번에 조회."""
    url = "https://en.wikipedia.org/w/api.php"
    params = {
        "action": "query",
        "titles": "|".join(names),
        "prop": "langlinks",
        "lllang": "ko",
        "lllimit": 500,
        "redirects": 1,
        "format": "json",
    }
    r = session.get(url, params=params, headers=HEADERS, timeout=20)
    r.raise_for_status()
    data = r.json().get("query", {})

    # 리다이렉트/정규화 역매핑 (원본 입력명 -> 최종 title)
    alias_to_final: dict[str, str] = {n: n for n in names}
    for item in data.get("normalized", []):
        alias_to_final[item["from"]] = item["to"]
    for item in data.get("redirects", []):
        src, dst = item["from"], item["to"]
        alias_to_final[src] = dst
        for k, v in list(alias_to_final.items()):
            if v == src:
                alias_to_final[k] = dst

    title_to_ko: dict[str, str] = {}
    for page in data.get("pages", {}).values():
        t = page.get("title", "")
        ll = page.get("langlinks")
        if t and ll:
            title_to_ko[t] = clean_ko_title(ll[0]["*"])

    out: dict[str, str] = {}
    for orig in names:
        final = alias_to_final.get(orig, orig)
        if final in title_to_ko:
            out[orig] = title_to_ko[final]
    return out


def try_hangulize_cli(name: str, nationality: str | None) -> str | None:
    """Go hangulize 바이너리가 로컬에 있으면 폴백 음차 수행."""
    exe = shutil.which("hangulize")
    if not exe or not nationality:
        return None
    lang = NAT_TO_HANGULIZE_LANG.get(nationality.strip().lower())
    if not lang:
        return None
    try:
        res = subprocess.run([exe, lang, name], capture_output=True, text=True, timeout=5)
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return None


def translate_team(team: str) -> str:
    if not team:
        return ""
    low = team.strip().lower()
    if low in TEAM_KO_MAP:
        return TEAM_KO_MAP[low]
    stripped = re.sub(r"\s+(fc|afc|cf|sc)$", "", low).strip()
    return TEAM_KO_MAP.get(stripped, team)


def embed_into_html(html_path: Path, payload: dict[str, Any]) -> bool:
    if not html_path.exists():
        return False
    html = html_path.read_text(encoding="utf-8")
    pattern = re.compile(
        r'(<script\s+id="embedded-data"\s+type="application/json">)(.*?)(</script>)',
        re.DOTALL,
    )
    if not pattern.search(html):
        return False
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html_path.write_text(
        pattern.sub(lambda m: f"{m.group(1)}{safe_json}{m.group(3)}", html, count=1),
        encoding="utf-8",
    )
    return True


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="선수명·팀명 한글화 반영 스크립트")
    parser.add_argument("--embed-html", action="store_true", help="갱신 결과를 index.html에 재내장")
    parser.add_argument("--refresh", action="store_true", help="캐시를 무시하고 위키백과 다시 조회")
    args = parser.parse_args()

    if not MERGED_JSON.exists():
        print(f"오류: {MERGED_JSON} 파일이 없습니다.")
        return 1

    payload = json.loads(MERGED_JSON.read_text(encoding="utf-8"))
    players: list[dict[str, Any]] = payload.get("players", [])

    cache: dict[str, str] = {}
    if not args.refresh and CACHE_PATH.exists():
        try:
            cache = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    # 아직 캐시에 없는 고유 이름 수집
    # (긴 풀네임 외에 Transfermarkt 짧은 이름/일반 표기도 함께 조회되도록 fallback 리스트 유지)
    all_names: list[str] = []
    seen: set[str] = set()
    for p in players:
        n = str(p.get("name", "")).strip()
        if n and n not in seen and n not in cache:
            seen.add(n)
            all_names.append(n)
        sn = str(p.get("short_name", "")).strip()
        if sn and len(sn.split()) >= 2 and sn not in seen and sn not in cache:
            seen.add(sn)
            all_names.append(sn)

    # 50개 단위 배치 조회
    if all_names:
        session = requests.Session()
        found_total = 0
        for i in range(0, len(all_names), 50):
            batch = all_names[i : i + 50]
            try:
                res = fetch_wiki_ko_batch(batch, session)
                cache.update(res)
                found_total += len(res)
                print(f"[Wiki KO] {i + 1}~{i + len(batch)} / {len(all_names)} -> {len(res)}명 매칭")
            except Exception as exc:
                print(f"[Wiki KO] 배치 오류 ({i + 1}~): {exc} -> 3초 후 재시도")
                time.sleep(3.0)
                try:
                    res = fetch_wiki_ko_batch(batch, session)
                    cache.update(res)
                    found_total += len(res)
                    print(f"[Wiki KO 재시도 성공] {i + 1}~{i + len(batch)} -> {len(res)}명 매칭")
                except Exception as exc2:
                    print(f"[Wiki KO 재시도 실패] {exc2}")
            time.sleep(1.2)
        CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"신규 캐시 저장: {found_total}명 -> {CACHE_PATH}")

    # 선수별 name_ko / team_ko 반영 (FPL 긴 이름은 앞+마지막 단어 축약형도 2차 시도)
    resolved_ko = 0
    fallback_candidates: list[tuple[dict[str, Any], str]] = []
    for p in players:
        name = str(p.get("name", "")).strip()
        short = str(p.get("short_name", "")).strip()
        ko = cache.get(name) or cache.get(short)
        if not ko:
            toks = name.split()
            if len(toks) >= 3:
                alt = f"{toks[0]} {toks[-1]}"
                ko = cache.get(alt)
                if not ko:
                    fallback_candidates.append((p, alt))
        if ko:
            p["name_ko"] = ko
            resolved_ko += 1
        p["team_ko"] = translate_team(str(p.get("team", "")))

    # 3+단어 풀네임 선수(예: Bruno Borges Fernandes -> Bruno Fernandes) 재조회
    alt_unique = sorted({alt for _, alt in fallback_candidates if alt not in cache})
    if alt_unique:
        session = requests.Session()
        for i in range(0, len(alt_unique), 50):
            batch = alt_unique[i : i + 50]
            try:
                res = fetch_wiki_ko_batch(batch, session)
                cache.update(res)
                print(f"[Wiki KO 2차 축약명] {i + 1}~{i + len(batch)} / {len(alt_unique)} -> {len(res)}명 매칭")
            except Exception as exc:
                print(f"[Wiki KO 2차] 배치 오류: {exc}")
            time.sleep(0.35)
        CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        for p, alt in fallback_candidates:
            if not p.get("name_ko") and cache.get(alt):
                p["name_ko"] = cache[alt]
                resolved_ko += 1

    # 미매칭 잔여 선수: Go hangulize 바이너리가 있으면 음차 폴백
    hangulized_cnt = 0
    if shutil.which("hangulize"):
        for p in players:
            if not p.get("name_ko"):
                hz = try_hangulize_cli(str(p.get("name", "")), p.get("nationality"))
                if hz:
                    p["name_ko"] = hz
                    resolved_ko += 1
                    hangulized_cnt += 1

    payload["meta"]["name_ko_count"] = resolved_ko
    MERGED_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"한글화 완료: {resolved_ko} / {len(players)}명 (hangulize 폴백: {hangulized_cnt}명)")

    if args.embed_html:
        ok = embed_into_html(HTML_PATH, payload)
        print(f"index.html 재내장: {'성공' if ok else '실패'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
