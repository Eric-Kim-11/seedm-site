"""python3 -m unittest discover -s tests   (네트워크 불필요)"""
import json, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import smartlink as sl
import sample
from release_page_v2 import render_index

PROFILES = sl.load_profiles()
OV = sl.load_overrides()["choseimeitai"]


def rag():
    rel = {"slug": "choseimeitai", "title": "超*生命体", "artist": "RAG POUND", "artist_slug": "ragpound",
           "release_date": "2026-12-17", "cover_file": "art/x.jpg", "aliases": [], "links": {
        "melon": {"kr": "https://melon/1"}, "genie": {"kr": "https://genie/1"}, "spotify": {"default": "https://open.spotify.com/album/1"},
        "youtube": {"default": "https://youtu.be/1"},
        "apple_music": {"kr": "https://music.apple.com/kr/album/1", "jp": "https://music.apple.com/jp/album/1", "default": "https://music.apple.com/us/album/1"},
        "itunes": {"jp": "https://itunes.apple.com/jp/album/id1", "default": "https://itunes.apple.com/us/album/id1"}}}
    return sl.apply_override(rel, {**OV, "links": {"line_music": {"jp": "https://music.line.me/jp/1"}}})


def names(rel, cc):
    return [d for d, _ in sl.ordered(rel, PROFILES[cc], PROFILES)]


class T(unittest.TestCase):
    def test_list_page_unchanged_without_smartlink(self):          # 5.1-8
        got = render_index(sample.TODAY, sample.YEST, sample.WEEK, now=sample.NOW)
        self.assertEqual(got, (ROOT / "tests/snapshots/index_before.html").read_text(encoding="utf-8"))

    def test_slug(self):
        self.assertEqual(sl.auto_slug("DIAN", "LOVE", "8800000123456"), "dian-love")
        self.assertEqual(sl.auto_slug("RAG POUND", "超*生命体", "8800424310776"), "rag-pound-310776")
        self.assertEqual(sl.auto_slug("우예린", "새벽", "8800000999999"), "release-999999")

    def test_slug_collision_and_short(self):
        row = lambda upc, artist, album, date: {"upc": upc, "artist": artist, "album": album, "release_date": date, "cover_url": "", "links": {}}
        al = [row("8800424310851", "강휘, 윤채아", "신나는 AI 트롯디스코", "2026-12-29"),
              row("8800424310844", "강태훈, 서린", "정통 AI 트롯 뽕짝 메들리", "2026-12-29"),
              row("8800000000022", "Band", "Hello", "2026-12-20"), row("8800000000011", "Band", "Hello!", "2026-12-10")]
        rel = sl.build_releases([], al, {"ai": {"upc": "8800424310851"}}, "2026-12-29", lookup=lambda u: {"apple_music": {}, "itunes": {}})
        got = {r["upc"]: s for s, r in rel.items()}
        self.assertEqual(got, {"8800424310851": "ai", "8800424310844": "ai-310844",          # 고정한 주소 유지, 짧은 건 UPC
                               "8800000000011": "band-hello", "8800000000022": "band-hello-000022"})   # 먼저 발매한 쪽이 유지

    def test_spotify_intl_stripped(self):
        self.assertEqual(sl.clean_url("spotify", "https://open.spotify.com/intl-ko/album/49nt"), "https://open.spotify.com/album/49nt")
        self.assertEqual(sl.clean_url("melon", "http://insecure"), "")

    def test_order_jp(self):                                        # 5.1-2
        n = names(rag(), "jp")
        self.assertEqual(n[:4], ["apple_music", "itunes", "line_music", "spotify"])
        self.assertEqual(n[-2:], ["melon", "genie"])

    def test_order_kr_us_global(self):
        self.assertEqual(names(rag(), "kr")[0], "melon")
        for cc in ("us", "global"):
            n = names(rag(), cc)
            self.assertEqual(n[0], "spotify"); self.assertEqual(n[-2:], ["melon", "genie"])

    def test_new_country_by_file_only(self):
        p = dict(PROFILES); p["tw"] = {"code": "tw", "lang": "en", "order": ["youtube", "spotify"]}
        self.assertEqual([d for d, _ in sl.ordered(rag(), p["tw"], p)][:2], ["youtube", "spotify"])

    def test_missing_link_hidden(self):
        r = rag(); r["links"].pop("spotify")
        self.assertNotIn("spotify", names(r, "us"))

    def test_override_survives_and_wins(self):
        r = rag(); sl.apply_override(r, {"links": {"apple_music": {"jp": "https://music.apple.com/jp/override"}}})
        self.assertEqual(sl.pick_link(r["links"], "apple_music", "jp"), "https://music.apple.com/jp/override")

    def test_og_tags(self):                                         # 5.1-3
        h = sl.render_release(rag(), PROFILES)
        self.assertIn('<meta property="og:title" content="RAG POUND - 超*生命体">', h)
        self.assertIn(f'content="{sl.SITE_URL}art/x.jpg"', h)
        self.assertEqual(h.count("<a class=\"btn\""), len(names(rag(), "global")))   # JS 꺼져도 링크 전부

    def test_escape(self):
        r = rag(); r["title"] = '<script>"x"</script>'
        self.assertNotIn("<script>\"x\"", sl.render_release(r, PROFILES))

    def test_site_files_and_redirect(self):                        # 5.1-1, 6
        d = Path(tempfile.mkdtemp())
        r = rag(); r["display_slug"] = "ChoSeimeitai"; r["aliases"] = ["rag_pound"]
        sl.write_site({"choseimeitai": r}, d, PROFILES)
        self.assertTrue((d / "r/choseimeitai/index.html").exists())
        self.assertIn("r/choseimeitai/", (d / "r/rag_pound/index.html").read_text(encoding="utf-8"))
        self.assertTrue((d / "a/ragpound/index.html").exists())
        shutil.rmtree(d)

    def test_js_ordering_matches_python(self):                      # 브라우저 로직(node) = 파이썬 로직
        h = sl.render_release(rag(), PROFILES)
        data = re.search(r"window\.__SL=(.*?);</script>", h, re.S).group(1)
        js = f"""
        const D={data}; const out=[];
        function mk(){{return {{children:[],set innerHTML(v){{this.children=[]}},appendChild(c){{this.children.push(c)}},
          setAttribute(k,v){{this[k]=v}},addEventListener(){{}}}}}}
        function run(url,tz,lang){{
          const box=mk(); global.window={{__SL:D}}; global.location={{search:url}};
          global.Intl={{DateTimeFormat:()=>({{resolvedOptions:()=>({{timeZone:tz}})}})}};
          global.navigator={{language:lang}};
          global.document={{getElementById:()=>box,createElement:()=>mk()}};
          global.URLSearchParams=URLSearchParams;
          eval({json.dumps(sl.SCRIPT)});
          return box.children.map(a=>a['data-dsp']);
        }}
        console.log(JSON.stringify([run('?c=jp','UTC','en'),run('?c=kr','UTC','en'),run('','Asia/Tokyo','en'),
          run('','Europe/Paris','fr'),run('','America/New_York','en'),run('','Asia/Seoul','ko'),run('?c=fr','UTC','en')]));"""
        got = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
        exp = [names(rag(), c) for c in ("jp", "kr", "kr", "kr", "kr", "kr", "kr")]   # 기본 한국, ?c=로만 변경
        self.assertEqual(got, exp)


class CLI(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
    def tearDown(self):
        shutil.rmtree(self.d)

    def test_set_order_rename_keep_override(self):                 # 5.1-6
        sl.cmd_set("x-album", "line_music", "jp", "https://lin.ee/abc", "123", self.d)
        sl.cmd_order("x-album", "jp", ["line_music", "spotify"], "123", self.d)
        ov = sl.cmd_rename("x-album", "NewName", "123", taken=["x-album"], odir=self.d)
        self.assertFalse((self.d / "x-album.json").exists())
        self.assertEqual(ov["aliases"], ["x-album"])
        self.assertEqual(ov["links"]["line_music"]["jp"], "https://lin.ee/abc")
        self.assertEqual(ov["order_override"]["jp"], ["line_music", "spotify"])
        self.assertEqual(ov["upc"], "123")
        self.assertEqual(sl.validate(self.d), [])
        # 재수집(build_releases)이 보정을 덮어쓰지 않음
        al = [{"upc": "123", "artist": "X", "album": "Album", "release_date": "2026-12-10", "cover_url": "", "links": {"spotify": {"default": "https://open.spotify.com/album/1"}}}]
        rel = sl.build_releases([], al, sl.load_overrides(self.d), "2026-12-17", lookup=lambda u: {"apple_music": {}, "itunes": {}})
        self.assertIn("newname", rel)
        self.assertEqual(rel["newname"]["links"]["line_music"]["jp"], "https://lin.ee/abc")
        d = Path(tempfile.mkdtemp()); sl.write_site(rel, d, PROFILES)   # 이전 슬러그가 새 주소로 이동
        self.assertIn("r/newname/", (d / "r/x-album/index.html").read_text(encoding="utf-8")); shutil.rmtree(d)

    def test_rejects(self):
        with self.assertRaises(SystemExit): sl.cmd_set("a", "melon", "kr", "http://no", "1", self.d)
        with self.assertRaises(SystemExit): sl.cmd_set("a", "nope", "kr", "https://x", "1", self.d)
        with self.assertRaises(SystemExit): sl.cmd_rename("a", "b", "1", taken=["B"], odir=self.d)
        with self.assertRaises(SystemExit): sl.cmd_rename("a", "bad slug!", "1", taken=[], odir=self.d)

    def test_validate_duplicates_and_bad_url(self):
        sl._write_ov("one", {"upc": "1", "aliases": ["Dup"]}, self.d)
        sl._write_ov("two", {"upc": "2", "aliases": ["dup"], "links": {"melon": {"kr": "http://x"}}}, self.d)
        e = " ".join(sl.validate(self.d))
        self.assertIn("슬러그 중복", e); self.assertIn("https가 아님", e)

    def test_status_and_urls(self):
        rows = sl.status_rows({"choseimeitai": rag()}, PROFILES)
        self.assertEqual(rows[0]["missing"]["jp"], [])                # 일본: 애플·아이튠즈·라인·스포티파이·유튜브 모두 있음
        self.assertIn("bugs", rows[0]["missing"]["kr"])
        u = sl.urls_for("choseimeitai")
        self.assertTrue(u["jp"].endswith("/r/choseimeitai/?c=jp"))


if __name__ == "__main__":
    unittest.main()
