# 서울 집값

매일 06:00(KST) GitHub Actions가 `scripts/build.py`를 실행해 `data/summary.json`을 갱신합니다.

## 키 (GitHub → Settings → Secrets → Actions)

| 이름 | 발급처 | 용도 | 필수 |
|---|---|---|---|
| `MOLIT_KEY` | data.go.kr — 국토교통부 아파트 매매·전월세, 연립다세대 매매·전월세 실거래가 (4개 활용신청) | 매매·전세 실거래 | ✅ |
| `ECOS_KEY` | ecos.bok.or.kr | 기준금리, 주택담보대출 금리 | |
| `RONE_KEY` | reb.or.kr/r-one | 주간 매매가격지수, 매매수급지수 | |
| `SEOUL_KEY` | data.seoul.go.kr | 정비구역(재개발·재건축) 목록 | |
| `APPLY_KEY` | data.go.kr (청약홈 분양정보·경쟁률) | 서울 분양 경쟁률, 입주 예정 물량 | 없으면 MOLIT_KEY로 시도 |
| `VWORLD_KEY` | vworld.kr (지오코더) | 빌라 지번 → 좌표. 정비구역 경계 안 거래만 골라냄 | |

## 로컬 실행

```
python scripts/build.py --sample      # 키 없이 샘플
python -m http.server 8765
```

## 정비구역 직접 추가 (`data/zones.json`)

신속통합기획·모아타운 등 API에 없는 구역을 넣습니다. `jibun`을 넣으면 그 지번만, 없으면 동 전체를 묶습니다.

```json
[{"name": "OO 모아타운", "gu": "중랑", "dong": "면목동", "type": "모아타운", "stage": 0, "jibun": ["123", "124-5"]}]
```

`type`: 재개발 · 재건축 · 신속통합기획 · 모아타운 / `stage`: 0 후보지 · 1 구역지정 · 2 조합설립 · 3 사업시행 · 4 관리처분 · 5 이주·착공

## 정비구역 경계

`data/shp/UD602_seoul.*` 는 국토교통부 연속주제도 「도시및주거환경정비/정비구역」(서울, 2026-11 기준) 원본 그대로입니다.
출처: 국토교통부 브이월드 공간정보 다운로드 (https://www.vworld.kr/dtmk/dtmk_ntads_s002.do?dsId=30335&svcCde=MK), 라이선스 CC BY-NC-ND.
새 구역이 지정되면 같은 페이지에서 `LSMD_CONT_UD602_서울.zip` 을 다시 받아 같은 이름으로 덮어씁니다.
`data/geo.json` 은 빌라 지번별 좌표 캐시입니다.
