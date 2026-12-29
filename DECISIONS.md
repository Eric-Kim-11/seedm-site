# DECISIONS
- 링크 출처: AlbumLinks 시트(UPC·커버URL·8개 DSP). release_watch가 이미 채우므로 한국 DSP 별도 수집 안 함.
- 목록 항목 ↔ AlbumLinks 매칭은 (아티스트,앨범) 이름(공백 제거·소문자). 날짜는 무시(AlbumLinks의 RAG POUND 발매일이 12-25로 틀려 있음).
- 페이지 대상 = 이번주 목록 ∪ AlbumLinks 중 `SMARTLINK_FROM`(2026-12-01)~오늘 발매 ∪ overrides. 목록 창이 지나도 공유 링크가 죽지 않게 함.
- 커버 우선순위: Drive 앨범아트 → AlbumLinks 커버URL → 애플 아트웍. 모두 사이트 내 파일로 저장(리사이즈 안 함: Pillow 미도입).
- 애플 조회 캐시 `data/apple_cache.json`: 커밋된 값 재사용, 비어 있는 UPC만 재조회(빌드당 30건 상한 — 애플 호출 제한 대비). 캐시 갱신은 로컬 빌드 후 커밋해야 영구 반영.
- 애플/iTunes `default` = us → jp → kr 순. 슬러그: 영문 있으면 `아티스트-앨범`, 아니면 `아티스트-UPC끝6자리`, 없으면 `release-…`. 겹치거나 3자 이하면 `-UPC끝6자리`를 붙임(먼저 발매한 앨범이 원래 주소 유지). 이미 배포된 짧은 주소는 `overrides/<슬러그>.json`으로 고정(`ai.json`).
- 스마트링크 생성 실패는 목록 빌드를 막지 않음(유튜브 링크 유지).
- 목록 카드는 기존과 같이 새 탭(iframe 임베드 호환).
