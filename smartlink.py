"""
SeedM 스마트링크 — 발매별 정적 페이지(/r/<slug>/), 아티스트 페이지(/a/<artist>/) 생성.
build.py가 호출한다. 외부 의존성 없음(표준 라이브러리 + 기존 gspread).

데이터: AlbumLinks 시트(UPC·커버·DSP 링크) + 애플 UPC 조회(kr/jp/us) + overrides/<slug>.json(수동 보정, 항상 우선)
순서 규칙: profiles/<국가코드>.json (파일만 추가하면 국가가 늘어남)
CLI: python smartlink.py status|set|order|rename|urls|recollect|publish  (README 참고)
"""
import json
import shutil
import re
import time
import unicodedata
import urllib.request
from html import escape
from pathlib import Path
from urllib.parse import quote, urlparse

BASE = Path(__file__).parent
SITE_URL = "https://link.seedm.net/"
ALBUMLINKS_ID = "1_uToP5RxLHK0i7mGqIMRzY164On-01xFHGe1jE0QiKY"
BEACON_URL = ""   # 클릭 집계 웹앱 주소(비면 기록 없이 이동만). 설치: docs/click-tracking/TODO 참고(TODO_HUMAN.md 4번)
SMARTLINK_FROM = "2026-12-01"   # 이 날짜 이후 발매는 목록 창(이번주)이 지나도 페이지 유지 (소급은 값을 낮추면 됨)

# AlbumLinks 시트 컬럼(0-base) — 헤더 이름으로 찾음
SHEET_DSP = {"멜론": "melon", "지니": "genie", "벅스": "bugs", "바이브": "vibe", "플로": "flo",
             "유튜브뮤직": "youtube", "스포티파이": "spotify", "애플뮤직": "apple_music", "아마존뮤직": "amazon_music"}   # 시트에 열이 없으면 건너뜀
KR_DSPS = {"melon", "genie", "bugs", "flo", "vibe"}          # 한국 DSP: 해외 프로필에선 맨 아래
DSP_NAMES = {  # (ko, 그 외) 표기. 새 DSP는 여기에 한 줄만 추가
    "melon": ("멜론", "Melon"), "genie": ("지니", "Genie"), "bugs": ("벅스", "Bugs"),
    "flo": ("플로", "FLO"), "vibe": ("바이브", "VIBE"), "youtube": ("YouTube", "YouTube"),
    "youtube_music": ("YouTube Music", "YouTube Music"), "spotify": ("Spotify", "Spotify"),
    "apple_music": ("Apple Music", "Apple Music"), "itunes": ("iTunes", "iTunes"),
    "line_music": ("LINE MUSIC", "LINE MUSIC"), "amazon_music": ("Amazon Music", "Amazon Music"),
}
ICON_DSPS = ["melon", "genie", "bugs", "flo", "vibe", "youtube_music", "spotify", "apple_music", "line_music", "youtube", "itunes", "amazon_music"]   # assets/dsp/<key>.png
ONLY_IN = {"itunes": {"jp"}}   # 이 DSP는 해당 국가에서만 노출(Apple Music과 중복)
VERB = {"ko": "듣기", "ja": "聴く", "en": "Listen"}
ALL_DSPS = list(DSP_NAMES)
UA = {"User-Agent": "Mozilla/5.0 (SeedM smartlink)"}


# ── 순수 함수 ────────────────────────────────────────────────────
def norm(s):
    return re.sub(r"\s+", "", (s or "")).lower()


def slugify(s):
    s = unicodedata.normalize("NFKD", s or "")
    return re.sub(r"[^a-z0-9]+", "-", s.encode("ascii", "ignore").decode().lower()).strip("-")


def auto_slug(artist, album, upc):
    """영문·숫자는 그대로, 그 외 문자뿐이면 '아티스트-upc끝6자리'."""
    s = slugify(f"{artist} {album}") if slugify(album) else ""
    if s:
        return s
    return f"{slugify(artist) or 'release'}-{(upc or '')[-6:] or 'x'}"


def unique_slug(base, upc, taken):
    """겹치거나 3자 이하면 UPC 끝 6자리를 붙인다(그래도 겹치면 -2, -3…). taken: 이미 쓰는 슬러그(소문자)."""
    tail = (upc or "")[-6:] or "x"
    s, n = (f"{base}-{tail}" if len(base) <= 3 or base.lower() in taken else base), 2
    while s.lower() in taken:
        s, n = f"{base}-{tail}-{n}", n + 1
    return s


def clean_url(dsp, url):
    url = (url or "").strip()
    if not url.startswith("https://"):
        return ""
    if dsp == "spotify":
        url = re.sub(r"(open\.spotify\.com)/intl-[a-z]{2,3}(-[A-Za-z]+)?/", r"\1/", url)
    return url


def load_profiles(d=BASE / "profiles"):
    return {p.stem.lower(): json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(d).glob("*.json"))}


def pick_link(links, dsp, cc):
    """프로필 국가 키 → default → (한국 DSP는 kr 키) → 없음."""
    v = links.get(dsp) or {}
    return v.get(cc) or v.get("default") or (v.get("kr") if dsp in KR_DSPS else "") or ""


def ordered(release, profile, profiles):
    """[(dsp, url)] — 프로필 순서 → 나머지 글로벌 DSP(글로벌 순서) → 한국 DSP(맨 아래)."""
    cc = profile["code"]
    links = release.get("links", {})
    order = (release.get("order_override") or {}).get(cc) or profile["order"]
    glob = profiles["global"]["order"]
    seq = list(order) + [d for d in glob if d not in order] + [d for d in ALL_DSPS if d not in order and d not in glob]
    if cc != "kr":
        seq = [d for d in seq if d not in KR_DSPS or d in order] + [d for d in seq if d in KR_DSPS and d not in order]
    out, seen = [], set()
    for d in seq:
        u = pick_link(links, d, cc)
        if u and d not in seen and cc in ONLY_IN.get(d, {cc}):
            seen.add(d)
            out.append((d, u))
    return out


def apply_override(rel, ov):
    """수동 보정: 링크는 빈 문자열이면 건드리지 않음(자리표시)."""
    for dsp, per in (ov.get("links") or {}).items():
        for cc, u in per.items():
            if clean_url(dsp, u):
                rel["links"].setdefault(dsp, {})[cc] = clean_url(dsp, u)
    for k in ("order_override", "aliases", "display_slug", "prerelease"):
        if ov.get(k) is not None:
            rel[k] = ov[k]
    return rel


# ── 수집 ────────────────────────────────────────────────────────
def apple_lookup(upc, countries=("kr", "jp", "us")):
    """애플 공개 조회(UPC). 반환 {'apple_music':{cc:url},'itunes':{cc:url},'art':url}. 실패는 빈 값(3회 재시도)."""
    out = {"apple_music": {}, "itunes": {}}
    for cc in countries:
        for _ in range(3):
            try:
                req = urllib.request.Request(f"https://itunes.apple.com/lookup?upc={upc}&country={cc}", headers=UA)
                data = json.load(urllib.request.urlopen(req, timeout=15))
                break
            except Exception:
                data = None
                time.sleep(2)
        time.sleep(1.2)
        for r in (data or {}).get("results", []):
            if r.get("collectionViewUrl"):
                out["apple_music"][cc] = r["collectionViewUrl"].split("?")[0]
                out["itunes"][cc] = f"https://itunes.apple.com/{cc}/album/id{r['collectionId']}"
                out.setdefault("art", (r.get("artworkUrl100") or "").replace("100x100bb", "1000x1000bb"))
    for k in ("apple_music", "itunes"):
        d = out[k]
        if d:
            d["default"] = d.get("us") or d.get("jp") or d.get("kr")
    return out


def load_albumlinks(creds):
    import gspread
    from google.oauth2.service_account import Credentials
    gc = gspread.authorize(Credentials.from_service_account_file(
        creds, scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"]))
    g = gc.open_by_key(ALBUMLINKS_ID).worksheet("AlbumLinks").get_all_values()
    h = {n: i for i, n in enumerate(g[0]) if n}
    rows = []
    for r in g[1:]:
        r = r + [""] * (len(g[0]) - len(r))
        if not r[h["아티스트명"]] or not r[h["앨범명"]]:
            continue
        links = {}
        for ko, dsp in SHEET_DSP.items():
            u = clean_url(dsp, r[h[ko]]) if ko in h else ""
            if u:
                links[dsp] = {"kr": u} if dsp in KR_DSPS else {"default": u}
        rows.append({"upc": r[h["UPC"]].strip(), "artist": r[h["아티스트명"]].strip(), "album": r[h["앨범명"]].strip(),
                     "release_date": r[h["발매일"]].strip(), "cover_url": r[h["커버이미지URL"]].strip(), "links": links})
    return rows


def load_overrides(d=BASE / "overrides"):
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(d).glob("*.json"))}


def build_releases(listed, al_rows, overrides, today_str, lookup=apple_lookup, cache=None, max_lookups=30):
    """listed: build.py의 목록 항목들(art_url 포함). 반환: slug → release dict.
    대상 = 목록 항목 ∪ (SMARTLINK_FROM~오늘 발매) ∪ overrides. 같은 앨범은 (아티스트,앨범) 이름으로 매칭."""
    cache = cache if cache is not None else {}
    by_name = {(norm(r["artist"]), norm(r["album"])): r for r in al_rows}
    by_upc = {r["upc"]: r for r in al_rows if r["upc"]}
    picked = {}
    for r in listed:
        k = (norm(r["artist"]), norm(r["album"]))
        picked[k] = {"listed": r, "al": by_name.get(k)}
    for r in al_rows:
        k = (norm(r["artist"]), norm(r["album"]))
        if k not in picked and SMARTLINK_FROM <= r["release_date"] <= today_str:
            picked[k] = {"listed": None, "al": r}
    for stem, ov in overrides.items():
        al = by_upc.get(ov.get("upc", ""))
        if al and (norm(al["artist"]), norm(al["album"])) not in picked:
            picked[(norm(al["artist"]), norm(al["album"]))] = {"listed": None, "al": al}
    # 슬러그 확정: override 이름(별칭 포함)이 먼저, 나머지는 (발매일, UPC) 순 — 먼저 나온 앨범의 주소가 나중 앨범 때문에 바뀌지 않음
    ov_of = {o["upc"]: (s, o) for s, o in overrides.items() if o.get("upc")}
    taken = {n.lower() for s, o in overrides.items() for n in (s, o.get("display_slug"), *(o.get("aliases") or [])) if n}
    slugs = {}
    for k, al in sorted(((k, p["al"]) for k, p in picked.items() if p["al"]), key=lambda x: (x[1]["release_date"], x[1]["upc"])):
        slugs[k] = ov_of.get(al["upc"], (None,))[0] or unique_slug(auto_slug(al["artist"], al["album"], al["upc"]), al["upc"], taken)
        taken.add(slugs[k].lower())
    out, lookups = {}, 0
    for k, p in picked.items():
        al, li = p["al"], p["listed"]
        if not al:
            continue   # AlbumLinks에 없으면 스마트링크 없음(목록은 기존 유튜브 링크 유지)
        slug, ov = slugs[k], ov_of.get(al["upc"], (None, {}))[1]
        rel = {"slug": slug, "upc": al["upc"], "title": al["album"], "artist": al["artist"],
               "artist_slug": slugify(al["artist"]) or f"artist-{(al['upc'] or 'x')[-6:]}",
               "release_date": (li or al)["release_date"] if li else al["release_date"],
               "links": json.loads(json.dumps(al["links"])), "cover_url": al["cover_url"],
               "art_url": (li or {}).get("art_url"), "aliases": [], "prerelease": False}
        if al["upc"]:
            c = cache.get(al["upc"])
            if c is None or (not c["apple_music"] and lookups < max_lookups):
                lookups += 1
                c = cache[al["upc"]] = lookup(al["upc"])
            for d in ("apple_music", "itunes"):
                for cc, u in c.get(d, {}).items():
                    rel["links"].setdefault(d, {}).setdefault(cc, u)
            rel["apple_art"] = c.get("art") or ""
        apply_override(rel, ov)
        out[slug] = rel
    return out


# ── 렌더 ────────────────────────────────────────────────────────
def _links_json(rel):
    return json.dumps({d: v for d, v in rel["links"].items() if v}, ensure_ascii=False).replace("</", "<\\/")


def _icon(d, up="../../"):
    return f'<img class="ic" src="{up}dsp/{d}.png" alt="" width="28" height="28">' if d in ICON_DSPS else f'<i class="ic">{escape(DSP_NAMES[d][1][0])}</i>'


def _buttons(release, profile, profiles):
    lang = 0 if profile["lang"] == "ko" else 1
    verb = VERB.get(profile["lang"], VERB["en"])
    return "".join(
        f'<a class="btn" data-dsp="{d}" href="{escape(u)}" target="_blank" rel="noopener">'
        f'{_icon(d)}<span>{escape(DSP_NAMES[d][lang])}</span><em>{verb}</em></a>' for d, u in ordered(release, profile, profiles))


STYLE = """@import url('https://fonts.googleapis.com/css2?family=Montserrat:wght@300..800&display=swap');
:root{--bg:#111;--fg:#f5f5f5;--muted:#8a8a8a;--card:#1c1c1c;--border:#262626;--accent:#00b8ff}
*{box-sizing:border-box;margin:0;padding:0}
html,body{background:var(--bg);color:var(--fg);font-family:Montserrat,'Pretendard Variable',-apple-system,'Hiragino Sans','Noto Sans JP',sans-serif}
body{min-height:100vh;padding:0 16px 56px}
.top{max-width:480px;margin:0 auto;padding:22px 0;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--border);margin-bottom:28px}
.top img{height:22px;display:block}
.top a:last-child{font-size:12px;font-weight:400;letter-spacing:.08em;color:var(--muted);text-decoration:none}
main{max-width:480px;margin:0 auto}
.cover{aspect-ratio:1;width:100%;background:var(--card);border-radius:8px;overflow:hidden}
.cover img{width:100%;height:100%;object-fit:cover;display:block}
h1{font-size:22px;font-weight:700;margin:22px 0 4px;letter-spacing:-.3px}
.artist{font-size:14px;color:var(--muted);margin-bottom:22px}
.btn{display:flex;justify-content:space-between;align-items:center;padding:15px 18px;margin-bottom:10px;border:1px solid var(--border);border-radius:10px;background:#181818;color:var(--fg);text-decoration:none;font-size:15px;font-weight:600}
.btn:active,.btn:hover{border-color:var(--accent)}
.btn{gap:12px}.btn span{flex:1}.ic{width:28px;height:28px;border-radius:7px;flex:none;display:block}
i.ic{background:#262626;color:#8a8a8a;font-size:13px;font-weight:700;font-style:normal;display:flex;align-items:center;justify-content:center}
.btn em{font-style:normal;font-size:12px;color:var(--accent)}
.list a{display:flex;gap:14px;align-items:center;padding:10px 0;border-bottom:1px solid var(--border);color:var(--fg);text-decoration:none;font-size:15px}
.list img{width:56px;height:56px;border-radius:6px;object-fit:cover;background:var(--card)}
.list small{display:block;color:var(--muted);font-size:12px;margin-top:3px}
#cc{background:#181818;color:var(--fg);border:1px solid var(--border);border-radius:8px;padding:8px 10px;font:inherit;font-size:13px}
.cb{display:flex;justify-content:flex-end;gap:8px;margin:0 0 16px}#cp{background:none;color:var(--accent);border:1px solid var(--border);border-radius:8px;padding:8px 12px;font:inherit;font-size:13px;cursor:pointer}#cp:hover{border-color:var(--accent)}
footer{margin-top:36px;padding-top:16px;border-top:1px solid var(--border);font-size:11px;color:var(--muted);display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap}
footer a{color:var(--muted)}
"""

# 국가: ?c= → 기본 한국(상단 셀렉트로 변경). 재정렬만 수행(HTML은 이미 global 순서로 전부 들어 있음).
SCRIPT = """(function(){
var D=window.__SL;if(!D)return;
function pick(){
  var q=(new URLSearchParams(location.search).get('c')||'').toLowerCase();
  return D.profiles[q]||D.profiles.kr;
}
function link(d,cc){var v=D.links[d]||{};return v[cc]||v['default']||(D.kr.indexOf(d)>=0?v.kr:'')||''}
function order(p){
  var cc=p.code,base=(D.override&&D.override[cc])||p.order,g=D.profiles.global.order,seq=base.slice(),i;
  g.concat(D.all).forEach(function(d){if(seq.indexOf(d)<0)seq.push(d)});
  if(cc!=='kr'){var a=[],b=[];seq.forEach(function(d){(D.kr.indexOf(d)>=0&&base.indexOf(d)<0?b:a).push(d)});seq=a.concat(b)}
  var out=[],s={};seq.forEach(function(d){var u=link(d,cc);if(u&&!s[d]&&(!D.only[d]||D.only[d].indexOf(cc)>=0)){s[d]=1;out.push([d,u])}});return out;
}
var p=pick(),box=document.getElementById('btns'),sel=document.getElementById('cc');
function draw(){
var ko=p.lang==='ko',verb=D.verb[p.lang]||D.verb.en;box.innerHTML='';
order(p).forEach(function(x){
  var a=document.createElement('a');a.className='btn';a.href=x[1];a.target='_blank';a.rel='noopener';a.setAttribute('data-dsp',x[0]);
  var ic=document.createElement(D.icons.indexOf(x[0])>=0?'img':'i');ic.className='ic';if(ic.tagName==='IMG'){ic.src='../../dsp/'+x[0]+'.png';ic.alt='';ic.width=28;ic.height=28}else{ic.textContent=D.names[x[0]][1].charAt(0)}a.appendChild(ic);
  var s=document.createElement('span');s.textContent=D.names[x[0]][ko?0:1];var e=document.createElement('em');e.textContent=verb;
  a.appendChild(s);a.appendChild(e);box.appendChild(a);
});}
if(sel){sel.value=p.code;sel.onchange=function(){p=D.profiles[sel.value];draw();var u=new URL(location.href);if(p.code==='kr')u.searchParams.delete('c');else u.searchParams.set('c',p.code);history.replaceState(null,'',u)}}
var cp=document.getElementById('cp');if(cp)cp.onclick=function(){var u=new URL(location.href);u.hash='';if(p.code==='kr')u.searchParams.delete('c');else u.searchParams.set('c',p.code);var t=u.href;var ok=function(){cp.textContent='Copied \u2713';setTimeout(function(){cp.textContent='Copy link'},1500)};
  if(navigator.clipboard)navigator.clipboard.writeText(t).then(ok,function(){prompt('Copy',t)});else prompt('Copy',t)};
draw();
if(D.beacon)box.addEventListener('click',function(ev){var a=ev.target.closest&&ev.target.closest('a');if(!a)return;
  try{navigator.sendBeacon(D.beacon,JSON.stringify({slug:D.slug,dsp:a.getAttribute('data-dsp'),profile:p.code,t:Date.now()}))}catch(e){}});
})();"""


def _top(up):
    """홈페이지식 상단바. up = 사이트 루트까지의 상대경로('../../' 등)."""
    return (f'<div class="top"><a href="https://seedm.net" target="_blank" rel="noopener">'
            f'<img src="{up}seedm_logo.png" alt="SeedM"></a><a href="https://seedm.net" target="_blank" rel="noopener">seedm.net</a></div>')


def _head(title, desc, image, url):
    t, d = escape(title, quote=True), escape(desc, quote=True)
    img = (f'<meta property="og:image" content="{escape(image, quote=True)}">'
           f'<meta name="twitter:image" content="{escape(image, quote=True)}">') if image else ""
    return (f'<!DOCTYPE html><html lang="ko"><head><meta charset="UTF-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{t}</title>'
            f'<meta name="description" content="{d}"><meta property="og:type" content="website">'
            f'<meta property="og:title" content="{t}"><meta property="og:description" content="{d}">'
            f'<meta property="og:url" content="{escape(url, quote=True)}"><meta property="og:site_name" content="SeedM">'
            f'{img}<meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{t}">'
            f'<meta name="twitter:description" content="{d}"><style>{STYLE}</style></head>')


def render_release(rel, profiles, beacon=""):
    g = profiles["global"]
    title = f'{rel["artist"]} - {rel["title"]}'
    url = f'{SITE_URL}r/{rel["slug"]}/'
    cover = rel.get("cover_file")                      # 사이트 내 상대경로(저장소/빌드 산출물에 저장한 파일)
    img_abs = f"{SITE_URL}{quote(cover)}" if cover else ""
    cover_html = f'<div class="cover"><img src="../../{escape(cover)}" alt="{escape(rel["title"])}"></div>' if cover else '<div class="cover"></div>'
    data = {"profiles": profiles, "links": {d: v for d, v in rel["links"].items() if v}, "override": rel.get("order_override") or {},
            "kr": sorted(KR_DSPS), "all": ALL_DSPS, "names": DSP_NAMES, "verb": VERB, "icons": ICON_DSPS, "only": {k: sorted(v) for k, v in ONLY_IN.items()}, "slug": rel["slug"], "beacon": beacon}
    dj = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return (_head(title, f'{rel["artist"]}의 「{rel["title"]}」 — 지금 들어보세요 · Listen now', img_abs, url)
            + f'<body>{_top("../../")}<main>{cover_html}<h1>{escape(rel["title"])}</h1><div class="artist">{escape(rel["artist"])}</div>'
            f'<div class="cb"><button id="cp" type="button">Copy link</button><select id="cc" aria-label="Country"><option value="kr">Korea</option><option value="jp">Japan</option><option value="us">United States</option><option value="global">Global</option></select></div>'
            f'<div id="btns">{_buttons(rel, profiles["kr"], profiles)}</div>'
            f'<footer><span>Distributed by <a href="https://seedm.net" target="_blank" rel="noopener">SeedM</a></span>'
            f'<a href="../../">New Releases</a> · <a href="../../a/{escape(rel["artist_slug"])}/">{escape(rel["artist"])}</a></footer></main>'
            f'<script>window.__SL={dj};</script><script>{SCRIPT}</script></body></html>')


def render_redirect(target_slug):
    u = f"{SITE_URL}r/{target_slug}/"
    return (f'<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="robots" content="noindex">'
            f'<meta http-equiv="refresh" content="0;url={u}"><link rel="canonical" href="{u}">'
            f'<script>location.replace("{u}"+location.search+location.hash)</script></head>'
            f'<body><a href="{u}">{u}</a></body></html>')


def render_artist(artist, slug, rels):
    rels = sorted(rels, key=lambda r: r["release_date"], reverse=True)
    top = rels[0]
    def _row(r):
        im = f'<img src="../../{escape(r["cover_file"])}" alt="">' if r.get("cover_file") else '<img alt="">'
        return (f'<a href="../../r/{escape(r["slug"])}/">{im}'
                f'<div>{escape(r["title"])}<small>{escape(r["release_date"])}</small></div></a>')
    items = "".join(_row(r) for r in rels)
    img = f'{SITE_URL}{quote(top["cover_file"])}' if top.get("cover_file") else ""
    return (_head(artist, f"{artist} — SeedM", img, f"{SITE_URL}a/{slug}/")
            + f'<body>{_top("../../")}<main><h1>{escape(artist)}</h1><div class="artist">SeedM</div><div class="list">{items}</div>'
            f'<footer><span>Distributed by <a href="https://seedm.net">SeedM</a></span><a href="../../">New Releases</a></footer>'
            f'</main></body></html>')


def write_site(releases, website, profiles, beacon=""):
    """website/r/<slug>/, website/a/<artist>/ 생성. 별칭 이동 페이지를 먼저 쓰고 본 페이지를 나중에 써서,
    대소문자 무시 파일시스템(맥)에서는 본 페이지가 이기고 리눅스(Actions)에서는 둘 다 남는다."""
    website = Path(website)
    for slug, rel in releases.items():
        for a in {rel.get("display_slug"), *(rel.get("aliases") or [])} - {None, slug}:
            (website / "r" / a).mkdir(parents=True, exist_ok=True)
            (website / "r" / a / "index.html").write_text(render_redirect(slug), encoding="utf-8")
    by_artist = {}
    for slug, rel in releases.items():
        d = website / "r" / slug
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(render_release(rel, profiles, beacon), encoding="utf-8")
        by_artist.setdefault((rel["artist_slug"], rel["artist"]), []).append(rel)
    for (aslug, artist), rels in by_artist.items():
        d = website / "a" / aslug
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(render_artist(artist, aslug, rels), encoding="utf-8")
    shutil.copyfile(Path(__file__).parent / "assets" / "seedm_logo.png", website / "seedm_logo.png")
    shutil.copytree(Path(__file__).parent / "assets" / "dsp", website / "dsp", dirs_exist_ok=True)
    (website / "share").mkdir(parents=True, exist_ok=True)
    (website / "share" / "index.html").write_text(render_share(releases), encoding="utf-8")


def render_share(releases):
    """직원용 링크 복사 페이지(/share/): 검색 + 발매별 복사 버튼. 슬러그를 몰라도 됨."""
    rows = "".join(
        f'<li data-q="{escape((r["artist"] + " " + r["title"]).lower(), quote=True)}">'
        f'<span><b>{escape(r["title"])}</b><i>{escape(r["artist"])}</i></span>'
        f'<button data-p="../r/{escape(r.get("display_slug") or s, quote=True)}/">링크 복사</button></li>'
        for s, r in sorted(releases.items(), key=lambda kv: (kv[1]["artist"].lower(), kv[1]["title"].lower())))
    css = (STYLE + "main{max-width:640px}.top{max-width:640px}h1{margin-top:0}"
           "input{width:100%;padding:13px 16px;font:inherit;font-size:16px;color:var(--fg);background:#181818;border:1px solid var(--border);border-radius:10px;margin-bottom:14px}"
           "input:focus{outline:0;border-color:var(--accent)}ul{list-style:none}"
           "li{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:12px 0;border-bottom:1px solid var(--border)}"
           "li b{font-weight:600}i{display:block;color:var(--muted);font-style:normal;font-size:13px;margin-top:2px}"
           "button{padding:8px 14px;font:inherit;font-size:12px;color:var(--accent);background:none;border:1px solid var(--border);border-radius:8px;cursor:pointer;white-space:nowrap}"
           "button:hover{border-color:var(--accent)}#cc{float:right;margin:0 0 12px 8px;background:#181818;color:var(--fg);border:1px solid var(--border);border-radius:8px;padding:8px 10px;font:inherit;font-size:13px}input{width:calc(100% - 150px)}")
    js = ("const q=document.getElementById('q'),L=[...document.querySelectorAll('li')];"
          "q.oninput=()=>L.forEach(l=>l.hidden=!l.dataset.q.includes(q.value.trim().toLowerCase()));"
          "document.querySelectorAll('button').forEach(b=>b.onclick=()=>{"
          "const u=new URL(b.dataset.p,location.href),c=document.getElementById('cc').value;if(c!=='kr')u.searchParams.set('c',c);navigator.clipboard.writeText(u.href);"
          "b.textContent='복사됨 ✓';setTimeout(()=>b.textContent='링크 복사',1500)})")
    return (f'<!DOCTYPE html><html lang="ko"><head><meta charset="UTF-8"><meta name="robots" content="noindex">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>SeedM 스마트링크 복사</title>'
            f'<style>{css}</style></head><body>{_top("../")}<main><h1>스마트링크 복사</h1>'
            f'<select id="cc"><option value="kr">Korea</option><option value="jp">Japan</option><option value="us">United States</option><option value="global">Global</option></select>'
            f'<input id="q" placeholder="아티스트 또는 앨범 검색" autofocus><ul>{rows}</ul></main><script>{js}</script></body></html>')


def fetch_cover(rel, website, art_dir):
    """커버: 목록 앨범아트(Drive) → AlbumLinks 커버URL → 애플 아트웍. 사이트 안에 저장(외부 주소 직접 사용 안 함)."""
    website = Path(website)
    if rel.get("art_url") and (website / rel["art_url"]).exists():
        rel["cover_file"] = rel["art_url"]
        return
    for url in (rel.get("cover_url"), rel.get("apple_art")):
        if not url:
            continue
        try:
            data = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20).read()
            ext = ".png" if data[:4] == b"\x89PNG" else ".jpg"
            p = Path(art_dir) / f"sl_{rel['slug']}{ext}"
            p.write_bytes(data)
            rel["cover_file"] = f"{p.parent.name}/{p.name}"
            return
        except Exception:
            continue


def release_link_map(releases):
    """목록 카드가 쓸 (아티스트,앨범) → 스마트링크 상대 주소."""
    return {(norm(r["artist"]), norm(r["title"])): f"r/{s}/" for s, r in releases.items()}

_norm = norm


# ── 관리 명령 (4단계) ───────────────────────────────────────────
ODIR = BASE / "overrides"
PROFILE_COUNTRIES = ("kr", "jp", "us")


def _read_ov(slug, odir=ODIR):
    p = Path(odir) / f"{slug}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _write_ov(slug, ov, odir=ODIR):
    Path(odir).mkdir(exist_ok=True)
    (Path(odir) / f"{slug}.json").write_text(json.dumps(ov, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _check_dsp(d):
    if d not in DSP_NAMES:
        raise SystemExit(f"알 수 없는 DSP '{d}'. 가능: {', '.join(ALL_DSPS)}")


def cmd_set(slug, dsp, country, url, upc, odir=ODIR):
    _check_dsp(dsp)
    if not clean_url(dsp, url):
        raise SystemExit("URL은 https:// 로 시작해야 합니다")
    ov = _read_ov(slug, odir) or {"upc": upc}
    ov.setdefault("links", {}).setdefault(dsp, {})[country] = clean_url(dsp, url)
    _write_ov(slug, ov, odir)
    return ov


def cmd_order(slug, country, order, upc, odir=ODIR):
    for d in order:
        _check_dsp(d)
    ov = _read_ov(slug, odir) or {"upc": upc}
    ov.setdefault("order_override", {})[country] = order
    _write_ov(slug, ov, odir)
    return ov


def cmd_rename(slug, new, upc, taken, odir=ODIR):
    """override 파일명이 곧 슬러그. 옛 슬러그는 aliases에 남겨 이동 페이지가 생긴다."""
    raw, new = new, new.lower()           # 폴더는 소문자, 원래 표기는 display_slug 이동 페이지로
    if not re.fullmatch(r"[A-Za-z0-9_-]+", new):
        raise SystemExit("새 슬러그는 영문·숫자·-·_ 만 가능")
    if new.lower() in {t.lower() for t in taken} - {slug.lower()}:
        raise SystemExit(f"슬러그 '{new}' 이미 사용 중")
    ov = _read_ov(slug, odir) or {"upc": upc}
    ov["aliases"] = sorted(set(ov.get("aliases") or []) | {slug} - {new})
    if raw != new:
        ov["display_slug"] = raw
    if (Path(odir) / f"{slug}.json").exists():
        (Path(odir) / f"{slug}.json").unlink()
    _write_ov(new, ov, odir)
    return ov


def validate(odir=ODIR, pdir=BASE / "profiles"):
    """발행 전 검증 오류 목록: URL https, DSP·순서 값, 슬러그/별칭 중복(대소문자 무시, 리눅스 경로 충돌 포함)."""
    errs, seen = [], {}
    profiles = load_profiles(pdir)
    for stem, ov in load_overrides(odir).items():
        for dsp, per in (ov.get("links") or {}).items():
            if dsp not in DSP_NAMES:
                errs.append(f"{stem}: 알 수 없는 DSP {dsp}")
            for cc, u in per.items():
                if u and not clean_url(dsp, u):
                    errs.append(f"{stem}: {dsp}.{cc} URL이 https가 아님")
        for cc, o in (ov.get("order_override") or {}).items():
            errs += [f"{stem}: order {cc}에 알 수 없는 DSP {d}" for d in o if d not in DSP_NAMES]
        for name in [stem, ov.get("display_slug")] + list(ov.get("aliases") or []):
            if not name:
                continue
            if seen.get(name.lower(), stem) != stem:
                errs.append(f"슬러그 중복: {name} ({seen[name.lower()]} / {stem})")
            seen[name.lower()] = stem
    for need in ("global", "kr"):
        if need not in profiles:
            errs.append(f"profiles/{need}.json 없음")
    return errs


def status_rows(releases, profiles, countries=PROFILE_COUNTRIES):
    """[{slug, missing:{cc:[dsp...]}}] — 프로필 노출 순서 중 링크가 없는 DSP."""
    rows = []
    for slug, rel in releases.items():
        miss = {cc: [d for d in (rel.get("order_override") or {}).get(cc, profiles[cc]["order"])
                     if not pick_link(rel["links"], d, cc)] for cc in countries if cc in profiles}
        rows.append({"slug": slug, "artist": rel["artist"], "title": rel["title"], "missing": miss})
    return rows


def urls_for(slug):
    u = f"{SITE_URL}r/{slug}/"
    return {"default": u, **{cc: f"{u}?c={cc}" for cc in PROFILE_COUNTRIES}}


def _creds():
    import os
    return os.environ.get("GOOGLE_CREDENTIALS_FILE", str(BASE / "credentials" / "google_credentials.json"))


def _load_all():
    from datetime import datetime, timedelta, timezone
    today = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
    cache_f = BASE / "data" / "apple_cache.json"
    cache = json.loads(cache_f.read_text(encoding="utf-8")) if cache_f.exists() else {}
    rels = build_releases([], load_albumlinks(_creds()), load_overrides(), today, cache=cache)
    return rels, cache, cache_f


def _find(rels, slug):
    hit = rels.get(slug) or next((r for s, r in rels.items() if s.lower() == slug.lower()), None)
    if not hit:
        raise SystemExit(f"슬러그 '{slug}' 없음 (발매일이 {SMARTLINK_FROM} 이후이고 AlbumLinks에 있어야 함)")
    return hit


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="smartlink")
    ap.add_argument("--json", action="store_true", help="결과를 JSON으로 출력(신디 연동용)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status"); s.add_argument("slug", nargs="?")
    s = sub.add_parser("set"); s.add_argument("slug"); s.add_argument("--dsp", required=True)
    s.add_argument("--country", default="default"); s.add_argument("--url", required=True)
    s = sub.add_parser("order"); s.add_argument("slug"); s.add_argument("--country", required=True); s.add_argument("--order", required=True)
    s = sub.add_parser("rename"); s.add_argument("slug"); s.add_argument("new")
    s = sub.add_parser("urls"); s.add_argument("slug")
    s = sub.add_parser("recollect"); s.add_argument("slug", nargs="?")
    s = sub.add_parser("publish"); s.add_argument("--dry-run", action="store_true", help="검증+빌드만, 커밋·푸시 안 함")
    a = ap.parse_args(argv)
    out = None
    if a.cmd == "publish":
        out = _publish(a.dry_run)
    else:
        rels, cache, cache_f = _load_all()
        if a.cmd == "status":
            rows = status_rows({a.slug: _find(rels, a.slug)} if a.slug else rels, load_profiles())
            out = rows
        elif a.cmd == "urls":
            out = urls_for(_find(rels, a.slug)["slug"])
        elif a.cmd == "recollect":
            targets = [_find(rels, a.slug)] if a.slug else list(rels.values())
            for r in targets:
                if r["upc"]:
                    cache[r["upc"]] = apple_lookup(r["upc"])
            cache_f.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
            out = {"recollected": [r["slug"] for r in targets]}
        else:
            r = _find(rels, a.slug)
            if a.cmd == "set":
                cmd_set(r["slug"], a.dsp, a.country, a.url, r["upc"])
            elif a.cmd == "order":
                cmd_order(r["slug"], a.country, [x.strip() for x in a.order.split(",")], r["upc"])
            elif a.cmd == "rename":
                cmd_rename(r["slug"], a.new, r["upc"], taken=list(rels))
            out = {"ok": True, "slug": a.new if a.cmd == "rename" else r["slug"], "next": "smartlink publish"}
    print(json.dumps(out, ensure_ascii=False, indent=1) if a.json else _pretty(out))


def _pretty(o):
    if isinstance(o, list):
        return "\n".join(f'{r["slug"]}: ' + (" | ".join(f"{cc} 누락 {','.join(m)}" for cc, m in r["missing"].items() if m) or "누락 없음") for r in o)
    return "\n".join(f"{k}: {v}" for k, v in o.items()) if isinstance(o, dict) else str(o)


def _publish(dry):
    import subprocess, sys
    errs = validate()
    if errs:
        raise SystemExit("검증 실패:\n" + "\n".join(errs))
    t = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(BASE / "tests")], capture_output=True, text=True)
    if t.returncode:
        raise SystemExit("테스트 실패(기존 목록 페이지 회귀 포함):\n" + t.stderr[-800:])
    b = subprocess.run([sys.executable, str(BASE / "build.py")], capture_output=True, text=True, env={**__import__("os").environ})
    if b.returncode or "스마트링크 생성 실패" in b.stdout:
        raise SystemExit("빌드 실패:\n" + (b.stdout + b.stderr)[-800:])
    if dry:
        return {"validated": True, "built": True, "pushed": False}
    g = lambda *c: subprocess.run(["git", *c], cwd=BASE, capture_output=True, text=True)
    g("add", "overrides", "data")
    if g("diff", "--cached", "--quiet").returncode == 0:
        return {"validated": True, "built": True, "pushed": False, "note": "변경 없음"}
    c = g("commit", "-m", "smartlink: 링크·순서 보정")
    p = g("push")
    return {"validated": True, "built": True, "pushed": p.returncode == 0, "detail": (c.stdout + p.stderr)[-300:]}


if __name__ == "__main__":
    main()
