# 고양특례시 민선 9기 공약·인수위백서·보도자료 매주 일요일 교차검증 시스템

## 구성 파일
- `update_goyang_policy.py`: 매주 고양특례시 뉴스포털 보도자료(`goyang.go.kr/news`, `q_bbsCode=1090`)를 수집하고, 선거공보물·인수위 활동백서 기준(`baseline_policies.json`)과 자동 교차매칭하여 JSON, CSV, 주간 마크다운 리포트, HTML 매트릭스를 갱신하는 파이썬 스크립트
- `goyang_policy_matrix.html`: 브라우저에서 바로 열어 분야별 필터링·검색·보도자료 대조·예산 차트·체크리스트 점검이 가능한 인터랙티브 교차검증 매트릭스
- `baseline_policies.json`: 민선 9기 5대 핵심 공약, 인수위 활동백서, 8대 교차검증 분야 및 2026.8~12 기초 보도자료 기준 데이터
- `.github/workflows/weekly_sunday_update.yml`: GitHub 저장소에 올리면 **매주 일요일 오전 9시(KST)** 자동으로 실행·커밋되는 GitHub Actions 워크플로

## 실행 방법
```bash
pip install -r requirements.txt

# 1) 최근 7일간 보도자료 수집 및 매트릭스 자동 업데이트
python update_goyang_policy.py --days 7 --pages 3 --fetch-body

# 2) 오프라인 구조 테스트
python update_goyang_policy.py --offline-test
```

## 매주 일요일 자동 실행 설정
1. **GitHub Actions (권장)**: 이 폴더를 GitHub 저장소에 올리면 `.github/workflows/weekly_sunday_update.yml`이 매주 일요일 오전 9시(KST) 자동 실행됩니다. GitHub Pages를 켜면 최신 `goyang_policy_matrix.html`을 웹에서 바로 조회할 수 있습니다.
2. **Linux / macOS Cron**:
   ```cron
   0 9 * * 0 cd /path/to/goyang_policy_tracker && /usr/bin/python3 update_goyang_policy.py --days 7 --pages 3 --fetch-body
   ```
