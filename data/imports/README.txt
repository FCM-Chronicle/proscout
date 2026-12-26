이 폴더(data/imports/)에 선수 스탯 CSV 파일을 아무 이름으로나 넣은 뒤
프로젝트 루트의 run_merge.bat 을 더블클릭하거나 아래 명령을 실행하세요:

  .venv\Scripts\python.exe scripts/merge_data.py --embed-html

자동 처리 기능:
1. 인코딩 자동 감지 (UTF-8, UTF-8-SIG, CP949/엑셀 CSV)
2. 파일명/컬럼명 기반 출처 자동 판별 (understat / sofascore / fotmob / transfermarkt)
3. FBref 2단 헤더 및 반복 헤더 자동 정리
4. 여러 개의 CSV(예: shooting.csv, passing.csv, defense.csv)를 선수 기준으로 자동 결합
5. Transfermarkt 데이터(data/raw_transfermarkt.json)와 자동 매칭 후 index.html 내장

권장 최소 컬럼: name(또는 Player), team(또는 Squad), minutes(또는 Min)
