# TODO_HUMAN
1. **서비스계정 권한**: Actions 시크릿 `GOOGLE_CREDENTIALS`의 서비스계정이 AlbumLinks 시트(`1_uToP5RxLHK0i7mGqIMRzY164On-01xFHGe1jE0QiKY`)를 읽을 수 있어야 함. 안 되면 시트 공유에 그 계정(뷰어) 추가. 안 되어도 기존 목록은 정상(스마트링크만 안 생김).
2. 배포: `git push origin smartlink` → PR 병합 → Actions 실행.
3. (선택) link.seedm.net: DNS CNAME → `eric-kim-11.github.io`, 저장소 Settings > Pages > Custom domain. `SITE_URL`(smartlink.py)도 변경.
4. (선택) 클릭 집계: ① 새 구글 시트에 탭 `clicks` 생성 ② 확장 프로그램 > Apps Script에 `docs/click-tracking/Code.gs` 붙여넣기 ③ 배포 > 웹 앱(실행: 나, 액세스: 모든 사용자) ④ 나온 주소를 `smartlink.py`의 `BEACON_URL`에 넣고 publish. 비워두면 집계 없이 동작.
