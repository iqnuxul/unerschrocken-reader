#!/usr/bin/env python3
"""德语 / 法语图书馆生成器。

  python3 src/site.py pages                       重新生成书架 index.html 和各书目录页（不需要密码）
  python3 src/site.py build src/books/momo/kapitel1.js ...
                                                  生成并加密章节精读页（需要密码，见下）

每本书一个文件夹 src/books/<slug>/：
  book.json     书的信息（见 src/README.md）
  kapitelN.js / chapitreN.js 或 <名字>_chN_data.js   第 N 章数据：const PAGE_TITLES = {...}; const data = [...];
  （可选）封面图放 img/ 下，在 book.json 的 cover 里写路径

密码：每本书一个，默认自动生成 = 书名首字母 + 年月（Le Petit Prince、2026-12 → lpp2612）。
想自己定：book.json 里写 "password": "..."；或写 "password_secret": "Secret 名"，从仓库 Secrets 读。
  python3 src/site.py passwords   列出每本书的密码
"""
import html, json, os, re, subprocess, sys, tempfile, glob

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOKS = os.path.join(ROOT, "src", "books")
SALT = "f2b4c6dd6e8a536cea0b8226272fe21b"
REMEMBER_DAYS = 365   # 勾选「记住密码」后，这台设备多少天内不用再输
AFDIAN = '<a href="https://afdian.com/a/einwohnervonb612" target="_blank" rel="noopener"'
esc = html.escape
CH_RE = r"(?:kapitel|chapitre|_ch)(\d+)(?:_data)?\.js$"   # kapitel5.js、chapitre5.js 或 money_ch5_data.js

# ---------- 法语书（book.json 里 "lang": "fr"）：在德语模板上换掉语音和文字 ----------
FR_REP = [
    ('发音由浏览器自带的德语语音合成。', '发音由浏览器自带的法语语音合成。'),
    ('/^de(-|_|$)/i.test(v.lang)', '/^fr(-|_|$)/i.test(v.lang)'),
    ('["Natural","Online","Google Deutsch","Katja","Conrad","Anna","Helena","Petra","Markus"]',
     '["Natural","Online","Google français","Denise","Henri","Amélie","Thomas","Audrey","Aurélie","Marie"]'),
    ('/de-DE/i.test(v.lang)', '/fr-FR/i.test(v.lang)'),
    ('u.lang = "de-DE"', 'u.lang = "fr-FR"'),
    ('没找到德语语音，可能会用默认语音朗读。可以在系统设置里添加德语语音包。',
     '没找到法语语音，可能会用默认语音朗读。可以在系统设置里添加法语语音包。'),
    ('const ABBR = [[/\\bjdm\\./g,"jemandem"],[/\\bjdn\\./g,"jemanden"],[/\\bjds\\./g,"jemandes"],[/\\betw\\./g,"etwas"]];',
     'const ABBR = [[/\\bqqn\\b\\.?/g,"quelqu\'un"],[/\\bqn\\b\\.?/g,"quelqu\'un"],[/\\bqqch\\b\\.?/g,"quelque chose"],[/\\bqch\\b\\.?/g,"quelque chose"]];'),
    ('.replace(/,\\s*[A-ZÄÖÜa-zäöüß-]+$/u,"")', '.replace(/,\\s*[\\p{L}-]+$/u,"")'),
    ('placeholder="搜索德语或中文…"', 'placeholder="搜索法语或中文…"'),
    ('.match(/[\\p{L}ß-]+/gu)', '.match(/[\\p{L}\'’-]+/gu)'),
]

def lang(b):
    return b.get("lang", "de")

def orig(c):   # 章节原文标题：法语书可写 "fr"，也兼容 "de"
    return c.get("fr") or c.get("de", "")


# ---------- 读取 ----------
def load_books():
    books = []
    for d in sorted(glob.glob(os.path.join(BOOKS, "*", "book.json"))):
        b = json.load(open(d, encoding="utf-8"))
        b["slug"] = os.path.basename(os.path.dirname(d))
        b.setdefault("prefix", b["slug"])
        b.setdefault("chapters", [])
        books.append(b)
    return sorted(books, key=lambda b: (b.get("month", "9999"), b["slug"]))

def index_file(b):
    return b.get("legacy", {}).get("index") or f"{b['prefix']}-index.html"

def chapter_file(b, n):
    if n == 1 and b.get("legacy", {}).get("first_page"):
        return b["legacy"]["first_page"]
    return f"{b['prefix']}{n}.html"

def chapter_key(b, n):
    if n == 1 and b.get("legacy", {}).get("first_key"):
        return b["legacy"]["first_key"]
    return f"{b['prefix']}{n}"

def data_files(b):
    out = {}
    for f in glob.glob(os.path.join(BOOKS, b["slug"], "*.js")):
        m = re.search(CH_RE, os.path.basename(f))
        if m: out[int(m.group(1))] = f
    return out

def chapter_info(b, n):
    if n <= len(b["chapters"]):
        return b["chapters"][n - 1]
    f = data_files(b).get(n)
    title = ""
    if f:
        m = re.search(r"(?:Kapitel|Chapitre)\s*\d+\s*[:：]\s*(.+?)\s*(\((?:S|p)\.|$)", open(f, encoding="utf-8").readline())
        if m: title = m.group(1)
    return {"de": title or (f"Chapitre {n}" if lang(b) == "fr" else f"Kapitel {n}"), "zh": "", "page": ""}

def published(b):
    return [n for n in sorted(set(range(1, len(b["chapters"]) + 1)) | set(data_files(b)))
            if os.path.exists(os.path.join(ROOT, chapter_file(b, n)))]

# ---------- 颜色 ----------
def mix(c, other, t):
    a = [int(c[i:i + 2], 16) for i in (1, 3, 5)]; o = [int(other[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * (1 - t) + y * t):02x}" for x, y in zip(a, o))

def palette(b):
    if "palette" in b: return b["palette"]["light"], b["palette"]["dark"]
    c = b["color"]
    return [c, mix(c, "#ffffff", .86), "#2e7d4f", "#dcefe2"], [mix(c, "#ffffff", .4), mix(c, "#16141a", .78), "#7fcf9c", "#1d3426"]

# ---------- 章节精读页 ----------
def build_page(b, n, datafile, out):
    h = open(os.path.join(ROOT, "src", "template.html"), encoding="utf-8").read()
    src = open(datafile, encoding="utf-8").read()
    m = re.search(r"const PAGE_TITLES\s*=\s*\{(.*?)\};", src, re.S)
    titles = {}
    if m:
        for k, v in re.findall(r'(\d+)\s*:\s*"((?:[^"\\]|\\.)*)"', m.group(1)): titles[int(k)] = json.loads(f'"{v}"')
    body = src[src.index("[", src.index("const data")) + 1:src.rindex("]")].strip().rstrip(",")
    for p in sorted({int(x) for x in re.findall(r"^\[(\d+),", body, re.M)}):
        titles.setdefault(p, "")
    pages = "const PAGES = {\n" + ",\n".join(f"  {k}: {json.dumps(v, ensure_ascii=False)}" for k, v in sorted(titles.items())) + "\n};"
    h = h.replace("const PAGES = {\n};", pages, 1).replace("const S = [\n];", "const S = [\n" + body + "\n];", 1)
    info = chapter_info(b, n)
    sub = f"{info['label']} · {orig(info)}" if info.get("label") else f"第 {n} 章 · {orig(info)}"
    lt, dk = palette(b)
    avatar = (f'<img class="avatar" src="{b["cover"]}" alt="{esc(b["title"])}" style="width:96px">' if b.get("cover") else "")
    rep = [('<title>Wu Zetian 逐句精读</title>', f'<title>{esc(b["title"])} 逐句精读</title>'),
           ('"wz-p"+p', f'"{b["prefix"]}-p"+p'), ('speak("Kaiserin")', f'speak({json.dumps(b.get("speak_word", "Bonjour" if lang(b) == "fr" else "Guten Tag"))})'),
           ('<img class="avatar" src="img/wu.png" alt="Wu Zetian" style="width:78px"><div><h1>Wu Zetian</h1>', f'{avatar}<div><h1>{esc(b["title"])}</h1>'),
           ('<div class="sub">Kaiserin · 624–705</div>', f'<div class="sub">{esc(sub)}</div>'),
           ('内容整理自 Pénélope Bagieu《Unerschrocken》德语版', f'内容节选自 {esc(b["author"])}《{esc(b["title"])}》（{esc(b["zh"])}）{"法语" if lang(b) == "fr" else "德语"}版'),
           ('"wz_"+k', f'"{chapter_key(b, n)}_"+k'), ('"wz_"+k', f'"{chapter_key(b, n)}_"+k'),
           ('--teal:#b3261e; --teal-soft:#fbe4e1; --red:#c79a1a; --red-soft:#f8efd2;', '--teal:%s; --teal-soft:%s; --red:%s; --red-soft:%s;' % tuple(lt)),
           ('--teal:#f29b94; --teal-soft:#3d2220; --red:#e6c35c; --red-soft:#38301a;', '--teal:%s; --teal-soft:%s; --red:%s; --red-soft:%s;' % tuple(dk)),
           ('--teal:#f29b94; --teal-soft:#3d2220; --red:#e6c35c; --red-soft:#38301a;', '--teal:%s; --teal-soft:%s; --red:%s; --red-soft:%s;' % tuple(dk)),
           ('href="./"', f'href="{index_file(b)}"'), ('href="./"', f'href="{index_file(b)}"')]
    if lang(b) == "fr": rep += FR_REP
    for o, nw in rep:
        assert o in h, o
        h = h.replace(o, nw, 1)
    open(out, "w", encoding="utf-8").write(h)

def auto_password(b):
    """自动密码 = 书名每个词的首字母 + 年月（YYMM）。如 Le Petit Prince、2026-12 → lpp2612。
    书名只有一个词时用前 4 个字母（Momo、2028-09 → momo2809）。"""
    import unicodedata
    t = unicodedata.normalize("NFKD", b["title"]).encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", t)
    ini = "".join(w[0] for w in words)
    if len(ini) < 3: ini = "".join(words)[:4]
    m = b.get("month", "")
    return ini + (m[2:4] + m[5:7] if len(m) >= 7 else "")

def password(b, sec=None):
    """每本书的密码。优先级：book.json 的 "password"（直接写明文）> "password_secret"（从仓库 Secret 读）> 自动密码。
    返回 (密码或 None, 说明)。"""
    if b.get("password"):
        return b["password"], "book.json 里写的"
    if b.get("password_secret"):
        name = b["password_secret"]
        sec = secrets() if sec is None else sec
        return sec.get(name) or os.environ.get(name), f"Secret {name}"
    return auto_password(b), "自动"

def secrets():
    s = {}
    try: s = json.loads(os.environ.get("SECRETS_JSON") or "{}")
    except ValueError: pass
    return s

def build(files):
    books = {b["slug"]: b for b in load_books()}
    sec = secrets()
    for f in files:
        f = os.path.abspath(f)
        m = re.search(r"src/books/([^/]+)/[^/]*?" + CH_RE, f)
        if not m or not os.path.exists(f) or m.group(1) not in books:
            print(f"跳过 {f}"); continue
        b, n = books[m.group(1)], int(m.group(2))
        pw, how = password(b, sec)
        if not pw:
            # 一本书缺密码不影响其他书：跳过它，在 Actions 页面上标黄提醒
            print(f"::warning::{b['zh']} 第 {n} 章没有发布：缺少密码（{how}）。"
                  f"请在仓库 Settings → Secrets and variables → Actions 里添加，再手动运行一次「发布图书馆」")
            continue
        with tempfile.TemporaryDirectory() as tmp:
            plain = os.path.join(tmp, chapter_file(b, n))
            build_page(b, n, f, plain)
            subprocess.run(["npx", "--yes", "staticrypt@3.5.4", plain, "-p", pw, "-s", SALT,
                            "--short", "--remember", str(REMEMBER_DAYS), "-d", ROOT,
                            "--template-title", f"{b['zh']} · 逐句精读",
                            "--template-instructions", f"《{b['zh']}》读书会成员专用，请输入密码",
                            "--template-placeholder", "密码",
                            "--template-button", "进入",
                            "--template-remember", f"记住密码（这台设备 {REMEMBER_DAYS} 天内不用再输）",
                            "--template-error", "密码不对，再试一次"],
                           check=True, cwd=tmp, stdout=subprocess.DEVNULL)
        # 每本书的密码分开记：不同书密码不同，共用一个位置会互相覆盖
        out = os.path.join(ROOT, chapter_file(b, n))
        page = open(out, encoding="utf-8").read()
        for k in ("staticrypt_passphrase", "staticrypt_expiration"):
            assert page.count(f'"{k}"') == 1, k
            page = page.replace(f'"{k}"', f'"{k}_{b["prefix"]}"')
        open(out, "w", encoding="utf-8").write(page)
        print(f"✓ {b['zh']} 第 {n} 章 → {chapter_file(b, n)}")

# ---------- 目录页与书架 ----------
HEAD = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>{title}</title>
<style>
:root{{color-scheme:light;--ink:#1f1b24;--muted:#6b6672;--line:#e7e2da}}
*{{box-sizing:border-box}}
body{{margin:0;background:#fff;color:var(--ink);font:16px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}}
.wrap{{max-width:960px;margin:0 auto;padding:48px 16px 60px;text-align:center}}
h1{{font-family:"Songti SC","Noto Serif CJK SC",Georgia,serif;font-weight:700;margin:0;font-size:clamp(34px,7vw,52px);letter-spacing:.04em}}
.de{{font-family:"Iowan Old Style",Palatino,Georgia,serif;font-style:italic;font-size:22px;color:var(--muted);margin:2px 0 0}}
.sub{{color:var(--muted);margin:10px auto 28px;max-width:56ch;font-size:15px}}
.credit{{margin:-12px 0 30px;font-size:14px;color:var(--muted)}}.credit a{{color:inherit;border-bottom:1px dotted currentColor;text-decoration:none}}
.back{{text-align:left;margin:-28px 0 18px;font-size:14px}}.back a{{color:var(--muted);text-decoration:none}}
footer{{color:var(--muted);font-size:13px;margin-top:40px}}
{css}
</style>
</head>
<body><div class="wrap">
"""
FOOT = f"""<footer>为爱发电：{AFDIAN} style="color:inherit">小怪</a><br>仅供语言学习，原作版权归作者与出版社所有。留言需要 GitHub 账号。</footer>
</div></body></html>
"""

def cover_html(b, cls="cv"):
    # 书架和目录页用书封 book_cover；没有的话退回 cover（精读页头像插画）
    img = b.get("book_cover") or b.get("cover")
    if img:
        return f'<img class="{cls}" src="{esc(img)}" alt="{esc(b["title"])}">'
    return (f'<div class="{cls} ph" style="--c:{b["color"]}"><b>{esc(b["zh"])}</b><i>{esc(b["title"])}</i>'
            f'<span>{esc(b["author"])}</span></div>')

SHELF_CSS = """
.year{display:flex;align-items:baseline;gap:10px;margin:34px 0 14px;text-align:left;border-bottom:2px solid var(--ink);padding-bottom:6px}
.year b{font-size:30px;font-family:Georgia,serif}.year span{color:var(--muted);font-size:14px}
.shelf{display:grid;grid-template-columns:repeat(auto-fill,minmax(270px,1fr));gap:16px;text-align:left}
.bk{display:flex;gap:14px;padding:14px;border:1px solid var(--line);border-radius:14px;color:inherit;text-decoration:none;background:#fff;min-width:0}
a.bk{border:2px solid var(--ink);box-shadow:4px 4px 0 var(--c);transition:transform .15s}a.bk:hover{transform:translate(-2px,-2px)}
.bk .cv{flex:0 0 86px;width:86px;height:120px;object-fit:contain;object-position:top;border-radius:6px}
.ph{background:var(--c);color:#fff;padding:8px;display:flex;flex-direction:column;justify-content:space-between;overflow:hidden}
.ph b{font-size:15px;line-height:1.25}.ph i{font-size:11px;font-family:Georgia,serif;line-height:1.2;opacity:.9}.ph span{font-size:10px;opacity:.8}
.bk .tx{min-width:0;flex:1}
.bk .m{font-size:13px;font-weight:700;color:var(--c)}
.bk h3{margin:0;font-size:18px;line-height:1.3}
.bk .t{font-family:"Iowan Old Style",Palatino,Georgia,serif;font-size:14px;color:var(--muted);line-height:1.3}
.bk .a{font-size:12.5px;color:var(--muted);margin-top:2px}.bk .a em{font-style:normal;border:1px solid var(--line);border-radius:999px;padding:0 7px;margin-left:4px}
.bk p{margin:6px 0 6px;font-size:13px;line-height:1.45}
.st{display:inline-block;font-size:12px;border-radius:999px;padding:1px 9px;background:#f1eee9;color:var(--muted)}
a.bk .st{background:var(--c);color:#fff}
.binder{margin-top:8px;text-align:left}
.tabs{display:flex;gap:6px;padding:0 18px;position:relative;z-index:1;flex-wrap:wrap}
.tabs a{position:relative;top:2px;display:inline-block;padding:9px 20px 8px;border:2px solid var(--ink);border-bottom:0;border-radius:14px 14px 0 0;background:#f4f0e8;color:var(--muted);text-decoration:none;font-weight:700;font-size:16px}
#t-de{background:#c9e2d3;color:#1f4d38}#t-fr{background:#cddbef;color:#1f3a63}#t-wish{background:#f6d6bd;color:#7a3c12}
#t-de:hover{background:#a9d1b9}#t-fr:hover{background:#b0c8ea}#t-wish:hover{background:#f1bf98}
.tabs a[aria-selected="true"]{background:#fff!important;color:var(--ink)!important;top:2px;padding-bottom:10px;box-shadow:0 -3px 0 var(--tc) inset}
.panel{border:2px solid var(--ink);border-radius:0 18px 18px 18px;padding:26px 22px 22px;background:#fff;box-shadow:6px 6px 0 #e9e3d8;
  background-image:radial-gradient(circle at 10px 50%,#fff 5px,transparent 6px);}
.panel[hidden]{display:none}
.panel .ph-h{text-align:center;margin-bottom:6px}
.panel .ph-h h2{font-family:"Songti SC","Noto Serif CJK SC",Georgia,serif;font-size:clamp(26px,5vw,36px);margin:0;letter-spacing:.04em}
.panel .ph-h .de{font-size:19px}
.panel .year:first-of-type{margin-top:18px}
@media(max-width:520px){.tabs{padding:0 6px;gap:4px}.tabs a{padding:8px 12px 7px;font-size:14.5px}.panel{padding:20px 14px 16px}}
.wish{margin:0 auto;max-width:760px;text-align:left;border:2px solid var(--ink);border-radius:18px;padding:22px 22px 10px;box-shadow:5px 5px 0 #d2691e;background:#fffaf3}
.panel .wish{border:0;box-shadow:none;background:none;padding:0}
.wish h2{margin:0 0 8px;font-size:24px}
.wish p{margin:0 0 10px;font-size:15px;line-height:1.65}
.wish-eg{font-size:13.5px;color:var(--muted);background:#fff;border:1px dashed var(--line);border-radius:10px;padding:8px 12px;margin-bottom:14px}
.wish-off{color:var(--muted);font-size:13px}
"""

WISH = """<section class="wish" id="wish">
<h2>📮 想读书单 · 投票</h2>
<p>想和大家一起读哪本德语书或法语书？在下面留言推荐，<b>一条留言写一本书</b>：中文名、德语或法语原名、作者，再写一句推荐理由。<br>
看到也想读的，就在那条留言上点 <b>👍</b> 投一票。读书会会参考票数来定之后的书单。</p>
<div class="wish-eg">例：<b>《朗读者》Der Vorleser</b> · Bernhard Schlink —— 篇幅不长，适合中级水平，电影也很好看。</div>
<div id="wishgc"><p class="wish-off">留言区加载中…（需要通过网址打开页面，留言需用 GitHub 账号登录）</p></div>
</section>
<script>
(function(){
  if(!/^https?:$/.test(location.protocol)) return;
  var box=document.getElementById("wishgc"); box.innerHTML="";
  var s=document.createElement("script"); s.src="https://giscus.app/client.js"; s.async=true; s.crossOrigin="anonymous";
  var a={"data-repo":"iqnuxul/unerschrocken-reader","data-repo-id":"R_kgDOVJoqpg","data-category":"Announcements",
    "data-category-id":"DIC_kwDOVJoqps4DIcKu","data-mapping":"specific","data-term":"wishlist","data-strict":"1",
    "data-reactions-enabled":"0","data-emit-metadata":"0","data-input-position":"top","data-theme":"light",
    "data-lang":"zh-CN","data-loading":"lazy"};
  for(var k in a) s.setAttribute(k,a[k]);
  box.appendChild(s);
})();
</script>
"""

LANGS = [("de", "德语区", "德语线上图书馆", "Deutsche Bibliothek", "#2a7a5a"),
         ("fr", "法语区", "法语线上图书馆", "Bibliothèque française", "#2f5f9e")]

def shelf_html(books):
    years = {}
    for b in books:
        years.setdefault(b.get("month", "")[:4], []).append(b)
    out = ""
    for y, bs in years.items():
        months = [int(b["month"][5:7]) for b in bs]
        out += f'<div class="year"><b>{y}</b><span>{(str(min(months)) + "–" + str(max(months))) if min(months) != max(months) else min(months)} 月</span></div>\n<div class="shelf">\n'
        for b in bs:
            link = b.get("link")
            if not link and published(b): link = index_file(b)
            nch = len([n for n in published(b) if not chapter_info(b, n).get("label")])
            status = b.get("status") or (f"{nch} 章已上线" if link else "即将开始")
            tag = "a" if link else "div"
            href = f' href="{esc(link)}"' if link else ""
            out += (f'<{tag} class="bk"{href} style="--c:{b["color"]}">{cover_html(b)}<div class="tx">'
                    f'<div class="m">{int(b["month"][5:7])} 月</div><h3>{esc(b["zh"])}</h3><div class="t">{esc(b["title"])}</div>'
                    f'<div class="a">{esc(b["author"])}' + (f'<em>{esc(b["tag"])}</em>' if b.get("tag") else "") + '</div>'
                    f'<p>{esc(b.get("note", ""))}</p><span class="st">{esc(status)}</span></div></{tag}>\n')
        out += "</div>\n"
    return out

TABS_JS = """<script>
(function(){
  var ids=["de","fr","wish"];
  function show(id){
    if(ids.indexOf(id)<0) id="de";
    ids.forEach(function(k){
      var p=document.getElementById("p-"+k), t=document.getElementById("t-"+k);
      p.hidden = k!==id; t.setAttribute("aria-selected", String(k===id));
    });
  }
  window.addEventListener("hashchange", function(){ show(location.hash.slice(1)); });
  show(location.hash.slice(1));
})();
</script>
"""

def build_shelf(books):
    out = HEAD.format(title="线上图书馆", css=SHELF_CSS)
    out += f'<p class="credit" style="margin:0 0 22px">♥ 为爱发电：{AFDIAN}>小怪</a></p>\n'
    tabs = "".join(f'<a id="t-{k}" href="#{k}" role="tab" style="--tc:{c}">{esc(label)}</a>' for k, label, _, _, c in LANGS)
    tabs += '<a id="t-wish" href="#wish" role="tab" style="--tc:#d2691e">我要推荐</a>'
    out += f'<div class="binder">\n<nav class="tabs" role="tablist">{tabs}</nav>\n'
    for k, label, h, sub, c in LANGS:
        bs = [b for b in books if b.get("lang", "de") == k]
        out += (f'<section class="panel" id="p-{k}" role="tabpanel">\n<div class="ph-h"><h2>{esc(h)}</h2><div class="de">{esc(sub)}</div>'
                f'<div class="sub" style="margin-bottom:6px">读书会书单 · 逐句精读：点单词发音，中文可遮住自测，每页可留言讨论</div></div>\n')
        out += shelf_html(bs) if bs else '<p class="soon" style="text-align:center">书单准备中</p>\n'
        out += '</section>\n'
    out += '<section class="panel" id="p-wish" role="tabpanel">\n' + WISH.replace('<section class="wish" id="wish">', '<div class="wish">').replace('</section>\n<script>', '</div>\n<script>', 1) + '</section>\n'
    out += '</div>\n' + TABS_JS
    open(os.path.join(ROOT, "index.html"), "w", encoding="utf-8").write(out + FOOT)

INDEX_CSS = """
.chs{max-width:640px;margin:0 auto;text-align:left;display:flex;flex-direction:column;gap:10px}
.ch{display:flex;align-items:center;gap:14px;padding:12px 16px;border:2px solid var(--ink);border-radius:14px;color:inherit;text-decoration:none;background:#fff}
a.ch{box-shadow:4px 4px 0 var(--c);transition:transform .15s}a.ch:hover{transform:translate(-2px,-2px)}
.ch.off{opacity:.5;border-style:dashed}
.ch .n{flex:0 0 32px;height:32px;border-radius:50%;background:var(--c);color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700}
.ch .n.w{flex:0 0 auto;min-width:32px;padding:0 9px;border-radius:999px;font-size:13px}
.ch .t{flex:1;min-width:0}.ch b{display:block;font-family:"Iowan Old Style",Palatino,Georgia,serif;font-size:18px}.ch i{font-style:normal;color:var(--muted);font-size:14px}
.ch .p,.ch em{font-size:13px;color:var(--muted);font-style:normal;white-space:nowrap}a.ch em{color:var(--c);font-weight:600}
@media(max-width:520px){.ch .p{display:none}}
.cover{height:200px;width:auto;margin:6px auto 18px;display:block}
.cover.ph{width:150px;border-radius:10px;text-align:left}.cover.ph b{font-size:22px}.cover.ph i{font-size:14px}.cover.ph span{font-size:12px}
.soon{color:var(--muted);border:2px dashed var(--line);border-radius:14px;padding:22px}
"""

GRID_CSS = """
.grid{display:flex;flex-wrap:wrap;justify-content:center;gap:28px 40px}
.pt{display:block;width:260px;color:inherit;text-decoration:none}
.pt img{display:block;width:240px;height:300px;object-fit:cover;margin:0 auto;border-radius:14px;transition:transform .25s}
a.pt:hover img{transform:translateY(-6px) rotate(-2deg) scale(1.04)}
.pt.off img{filter:grayscale(1);opacity:.45}
.pt b{display:block;margin-top:10px;font-family:"Iowan Old Style",Palatino,Georgia,serif;font-size:24px;line-height:1.25;color:var(--c)}
.pt img.bc{object-fit:contain}
.pt.off b{color:var(--muted)}
.pt i{display:block;font-family:"Iowan Old Style",Palatino,Georgia,serif;font-size:17px;color:var(--muted)}
.pt span{display:block;font-size:13px;color:var(--muted);margin-top:4px}
.photos{margin:44px auto 0;max-width:720px;text-align:left;font-size:12.5px;color:var(--muted)}.photos summary{cursor:pointer;text-align:center}.photos a{color:inherit}
@media(max-width:600px){.grid{gap:24px 12px}.pt{width:calc(50% - 6px)}.pt img{width:100%;height:auto;aspect-ratio:4/5}.pt b{font-size:19px}.pt i{font-size:15px}}
@media (prefers-reduced-motion:reduce){.pt img{transition:none}}
"""

def build_portraits(b):
    """目录页的人物照片版（book.json 里 "layout": "portraits"）：每章一张照片，章节里写 img / role / credit。"""
    pub, files, cards, credits = set(published(b)), data_files(b), "", []
    for n, c in enumerate(b["chapters"], 1):
        nx = b["chapters"][n]["page"] - 1 if n < len(b["chapters"]) else None
        info = f'第 {c["page"]}' + (f'–{nx}' if nx and nx > c["page"] else "") + ' 页'
        if n in files: info += f' · {len(re.findall(r"^\[\d+,", open(files[n], encoding="utf-8").read(), re.M))} 句'
        if n not in pub: info += " · 待更新"
        inner = (f'<img src="{esc(c.get("img") or b.get("book_cover", ""))}" alt="{esc(orig(c))}" loading="lazy"{"" if c.get("img") else ' class="bc"'}><b>{esc(orig(c))}</b>'
                 f'<i>{esc(c.get("role") or c.get("zh", ""))}</i><span>{info}</span>')
        col = PORTRAIT_COLORS[(n - 1) % len(PORTRAIT_COLORS)]
        cards += (f'<a class="pt" href="{chapter_file(b, n)}" style="--c:{col}">{inner}</a>\n' if n in pub
                  else f'<div class="pt off">{inner}</div>\n')
        cr = c.get("credit")
        if cr:
            lic = f'<a href="{esc(cr["lic_url"])}" target="_blank" rel="noopener">{esc(cr["lic"])}</a>' if cr.get("lic_url") else esc(cr["lic"])
            credits.append(f'<a href="{esc(cr["url"])}" target="_blank" rel="noopener">{esc(orig(c))}</a>：{esc(cr["by"])}，{lic}')
    out = HEAD.format(title=f'{esc(b["zh"])} · 逐句精读', css=GRID_CSS)
    out += (f'<p class="back"><a href="./">← 返回书架</a></p>\n<h1>{esc(b["zh"])}</h1>\n<div class="de">{esc(b["title"])}</div>\n'
            f'<div class="sub">{esc(b["author"])} · 逐句精读：点单词发音，中文可遮住自测，每页可留言讨论</div>\n'
            f'<p class="credit">♥ 为爱发电：{AFDIAN}>小怪</a></p>\n<div class="grid">\n{cards}</div>\n')
    if credits:
        out += f'<details class="photos"><summary>照片来源（Wikimedia Commons，均经裁剪）</summary><p>{"<br>".join(credits)}</p></details>\n'
    open(os.path.join(ROOT, index_file(b)), "w", encoding="utf-8").write(out + FOOT)

PORTRAIT_COLORS = ["#6a3fa0", "#c4621a", "#ab3466", "#b3261e", "#d4541f", "#2f6fb0", "#234495", "#958523", "#23958f"]

def build_index(b):
    if b.get("layout") == "portraits": return build_portraits(b)
    pub = set(published(b))
    nums = sorted(set(range(1, len(b["chapters"]) + 1)) | set(data_files(b)) | pub)
    rows = ""
    for n in nums:
        c = chapter_info(b, n)
        num = f'<span class="n w">{esc(c["label"])}</span>' if c.get("label") else f'<span class="n">{n}</span>'
        inner = (f'{num}<span class="t"><b>{esc(orig(c))}</b><i>{esc(c.get("zh", ""))}</i></span>'
                 + (f'<span class="p">{"p." if lang(b) == "fr" else "S."} {c["page"]}</span>' if c.get("page") else ""))
        rows += (f'<a class="ch" href="{chapter_file(b, n)}">{inner}<em>开始读 →</em></a>\n' if n in pub
                 else f'<div class="ch off">{inner}<em>待更新</em></div>\n')
    if not rows:
        rows = '<div class="soon">章节即将上线</div>\n'
    out = HEAD.format(title=f'{esc(b["zh"])} · 目录', css=INDEX_CSS)
    out += (f'<p class="back"><a href="./">← 返回书架</a></p>\n<h1>{esc(b["zh"])}</h1>\n<div class="de">{esc(b["title"])}</div>\n'
            f'<div class="sub">{esc(b["author"])} · 按章节逐句精读（页面密码另设）</div>\n'
            f'<div style="--c:{b["color"]}">{cover_html(b, "cover")}\n<div class="chs">\n{rows}</div></div>\n')
    open(os.path.join(ROOT, index_file(b)), "w", encoding="utf-8").write(out + FOOT)

def pages():
    books = load_books()
    n = 0
    for b in books:
        if not b.get("link") and (published(b) or data_files(b) or b["chapters"]):
            build_index(b); n += 1
    build_shelf(books)
    print(f"✓ 书架和 {n} 个目录页已更新")

if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "pages": pages()
    elif len(sys.argv) >= 3 and sys.argv[1] == "build": build(sys.argv[2:])
    elif len(sys.argv) >= 2 and sys.argv[1] == "passwords":
        for b in load_books():
            if b.get("link"): continue
            pw, how = password(b)
            print(f"{b.get('month', ''):8} {b['zh']}《{b['title']}》  {pw or '（缺 ' + how + '）'}  [{how}]")
    else: print(__doc__)
