# BecomeAScout

Python 3.11+ 기반 로컬 축구 스카우팅 데이터 수집·통합 파이프라인 및 단일 HTML 시각화 대시보드입니다.
광고나 외부 백엔드 서버 없이 브라우저에서 `index.html`을 바로 열어 사용할 수 있습니다.

## 폴더 구조

```text
becomeascout/
├── config.py                    # merge_data.py용 리그/팀명 매핑/매칭 임계값 설정
├── requirements.txt             # Python 의존성
├── scripts/
│   ├── __init__.py
│   ├── collect_data.py          # Understat + Sofascore(또는 FotMob) + Transfermarkt 수집기
│   └── merge_data.py            # 선수 매칭, 수동 보정, 출처 접두사 보존, Per 90 파생, JSON/CSV/HTML 내장
├── raw/                         # 원본 응답 JSON 캐시 (자동 생성)
│   └── {season}/{league}/{source}/*.json
├── data/
│   ├── raw_understat.json       # Understat 1차 정제본
│   ├── raw_sofascore.json       # Sofascore 1차 정제본 (--action-source fotmob 시 raw_fotmob.json)
│   ├── raw_transfermarkt.json   # Transfermarkt 1차 정제본
│   ├── manual_map.json          # 수동 선수 매칭 보정 파일
│   ├── unmatched_report.json    # 미매칭·모호 케이스 리포트
│   ├── players_merged.json      # 통합 최종 JSON
│   └── players_merged.csv       # 통합 최종 CSV (UTF-8-SIG, Excel 호환)
├── logs/
│   ├── collect.log              # 수집기 상세 로그 및 에러
│   └── pipeline.log             # 병합기 로그
└── index.html                   # 단일 HTML 스카우팅 대시보드 (Chart.js CDN)
```

## 설치

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 실행 방법

### 1. 원천 데이터 수집 (`EPL 2026/27` 기본)

```powershell
python scripts/collect_data.py
```

- 원본 응답은 `raw/{season}/{league}/{source}/*.json`에 캐싱되므로 재실행 시 중복 요청을 건너뜁니다.
- 강제 재수집: `--refresh`
- 단일 리그: `--league LA_LIGA`, `BUNDESLIGA`, `SERIE_A`, `LIGUE_1`, `EREDIVISIE`, `LIGA_PORTUGAL`, `JUPILER_PRO`
- 여러 리그를 함께 수집하려면 `--leagues`를 사용합니다. 예를 들어 EPL에 네덜란드·포르투갈·벨기에 리그를 더할 수 있습니다.
- 세부 액션 출처 전환: `--action-source fotmob`
- Transfermarkt 부 포지션까지 추가 수집: `--tm-profiles` (선수별 추가 요청 발생)

### 여러 리그를 대시보드에 함께 반영

```powershell
python scripts/collect_data.py --leagues EPL,EREDIVISIE,LIGA_PORTUGAL,JUPILER_PRO --season 2026/27
python scripts/merge_data.py --league EPL --season 2026 --embed-html
```

- 에레디비시, 리가 포르투갈, 벨기에 프로리그 데이터도 수집되어 대시보드의 리그 필터에 표시됩니다.
- 위 세 리그는 Understat을 지원하지 않아 해당 출처 수집은 자동으로 건너뜁니다. Sofascore/FotMob 접근이 차단되면 해당 데이터는 포함되지 않으며, Transfermarkt 등 수집에 성공한 출처만 병합됩니다.

### PitchAPI 고급 경기 지표

PitchAPI는 경기별 선수 고급 지표와 슈팅 xG/xGOT를 제공합니다. 무료 API 키가 필요하며, 키는 소스 코드나 채팅에 넣지 마세요. [PitchAPI에서 키 발급](https://pitchapi.dev/get-api-key) 후 같은 PowerShell 창에서 다음처럼 설정합니다.

```powershell
$env:PITCHAPI_API_KEY = "발급받은 키"
```

전체 시즌을 받기 전에 특정 리그의 데이터 제공 여부만 확인하려면 첫 완료 경기만 조회합니다. 원본 데이터 파일은 변경하지 않습니다.

```powershell
python scripts/collect_data.py --leagues EPL,SERIE_A --season 2026/27 --sources pitchapi --probe-pitchapi
```

확인 후 시즌 전체를 수집하려면:

```powershell
$env:PITCHAPI_API_KEY = "발급받은 키"
python scripts/collect_data.py --leagues EPL,LA_LIGA,BUNDESLIGA,SERIE_A,LIGUE_1,EREDIVISIE,LIGA_PORTUGAL,JUPILER_PRO --season 2026/27 --sources pitchapi
python scripts/merge_data.py --league EPL --season 2026/27 --embed-html
```

- EPL도 PitchAPI 고급 지표를 수집해 다른 리그와 같은 지표로 비교할 수 있습니다. 기존 FPL 지표는 별도로 유지됩니다.
- 무료 플랜은 현재 시즌과 직전 시즌 데이터를 제공하며, 경기별 API 응답은 `raw/`에 캐시됩니다. 수집 성공 후 다시 병합하면 대시보드의 `PitchAPI` 고급 지표 컬럼에 반영됩니다.
- 이미 받은 리그 데이터가 있으면 같은 시즌의 `raw_pitchapi.json`에 보존되므로, 누락된 리그만 따로 수집해도 기존 리그 원본을 덮어쓰지 않습니다.
- API 키는 환경 변수에서만 읽으며, 저장된 응답 캐시에 포함되지 않습니다.

### 2. 데이터 통합 및 정규화 (`data/raw_*.json` → `players_merged`)

```powershell
python scripts/merge_data.py --league EPL --season 2026/27 --embed-html
```

- `--embed-html` 옵션을 주면 병합 결과가 `index.html` 내부 `<script id="embedded-data">`에 직접 내장되어, 브라우저에서 열자마자 데이터가 표시됩니다.
- 수동 매칭 보정이 필요하면 `data/unmatched_report.json`의 `manual_map_snippet`을 `data/manual_map.json`의 `overrides`에 복사해 `enabled: true`와 `target_player_id`를 설정한 뒤 `merge_data.py`를 다시 실행하세요.

### 3. 대시보드 열기

`index.html`을 브라우저에서 바로 엽니다.
- 내장된 데이터가 자동 로드됩니다.
- 상단 **JSON 불러오기** 버튼이나 드래그 앤 드롭으로 다른 `players_merged.json`을 언제든 바꿀 수 있습니다.
