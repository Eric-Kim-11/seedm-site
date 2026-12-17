"""회귀 테스트용 고정 샘플 (release_page_v2 샘플과 동일, 시각 고정)."""
from datetime import datetime, timedelta

NOW = datetime(2026, 6, 2, 12, 10)
def _d(o): return (NOW + timedelta(days=o)).strftime("%Y-%m-%d")
TODAY = [{"artist": "DIAN", "album": "LOVE", "release_date": _d(0), "tracks": ["LOVE", "LOVE (Inst.)"]},
         {"artist": "우예린", "album": "Midnight Blue", "release_date": _d(0), "tracks": ["Midnight Blue", "Rainy Window"],
          "yt_channel": "https://www.youtube.com/@yerin", "art_url": "art/x.jpg"}]
YEST = [{"artist": "Moody Trio", "album": "Blue Note Diary", "release_date": _d(-1), "tracks": ["Intro", "Diary"]}]
WEEK = TODAY + YEST + [{"artist": "노을", "album": "Sunset", "release_date": _d(-4), "tracks": ["Sunset"]}]
