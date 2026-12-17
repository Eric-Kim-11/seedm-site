# 기존 사이트 조사 (2026-12-17)
- 데이터: 발매리스트 시트(`build.py` SPREADSHEET_ID)의 M=아티스트, N=앨범, O=발매일, AA=트랙. 취소선 행 제외. 유튜브 채널은 아티스트DB 탭 G열.
- 생성: `build.py` → `release_page_v2.render_index` → `website/index.html` (+ Drive 앨범아트 `website/art/`). `website/`는 gitignore, Actions가 매번 새로 빌드.
- 실행: GitHub Actions `build.yml` — push(main), 수동, 하루 3회(KST 09:10/13:10/18:10), keepalive 잡.
- 항목 필드: artist, album, release_date, tracks, yt_channel, art_url. **UPC 없음** → AlbumLinks 시트(`1_uToP…`)에서 (아티스트,앨범) 이름으로 매칭.
- 배포: main 브랜치 → Pages 아티팩트(website/).
