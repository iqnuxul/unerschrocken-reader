#!/usr/bin/env python3
"""自动精读笔记：把整本书放进 uploads/，自动识别章节、逐页写精读笔记、加密发布。

  python3 src/autonotes.py run          处理 uploads/ 里的新书，再把所有没写完的章节写完（GitHub Actions 用这个）
  python3 src/autonotes.py ingest FILE  只拆书（识别书名、语言、章节），不写笔记
  python3 src/autonotes.py notes SLUG   只给某本书写还没写的章节

支持的格式：.epub（最好）、.pdf（必须是能复制文字的 PDF，扫描版不行）、.txt
需要：CLAUDE_CODE_OAUTH_TOKEN（Claude 会员，claude setup-token 生成）或 ANTHROPIC_API_KEY。每本书的密码自动生成（书名首字母 + 年月），见 src/site.py。
"""
import concurrent.futures as cf
import datetime, glob, html, json, os, posixpath, re, subprocess, sys, time, unicodedata, zipfile
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOKS = os.path.join(ROOT, "src", "books")
UPLOADS = os.path.join(ROOT, "uploads")
MODEL = os.environ.get("NOTES_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("NOTES_EFFORT", "medium")
WORKERS = int(os.environ.get("NOTES_WORKERS") or (2 if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") else 4))
MAX_MINUTES = float(os.environ.get("NOTES_MAX_MINUTES", "0") or 0)   # 0 = 不限时
PAGE_CHARS = 1400          # EPUB / TXT 没有页码，按约这么多字符切成一「页」
START = time.time()
EXTS = (".epub", ".pdf", ".txt")
COLORS = ["#2f5f9e", "#c26a1b", "#2a7a5a", "#8e3b8a", "#b3261e", "#3d6f7a", "#7a5c2e", "#5b4fa8"]


def log(*a):
    print(*a, flush=True)


def summary(md):
    """写进 GitHub Actions 运行页面的摘要。"""
    log(md)
    p = os.environ.get("GITHUB_STEP_SUMMARY")
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write(md + "\n\n")


# ====================================================================== 拆书
def clean(s):
    s = s.replace("­", "").replace("\xa0", " ")
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


class _Text(HTMLParser):
    """XHTML → 纯文本，段落之间空一行；遇到要切分的锚点 id 时插入标记。"""
    BLOCK = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "section", "tr", "br", "hr"}
    SKIP = {"script", "style", "head", "title"}

    def __init__(self, anchors):
        super().__init__(convert_charrefs=True)
        self.out, self.anchors, self.skip = [], anchors, 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP: self.skip += 1
        a = dict(attrs)
        if a.get("id") in self.anchors: self.out.append(f"\n\x00{a['id']}\x00\n")
        if tag in self.BLOCK: self.out.append("\n\n")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in self.SKIP: self.skip -= 1

    def handle_endtag(self, tag):
        if tag in self.SKIP: self.skip = max(0, self.skip - 1)
        if tag in self.BLOCK: self.out.append("\n\n")

    def handle_data(self, d):
        if not self.skip: self.out.append(d.replace("\n", " "))


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def read_epub(path):
    z = zipfile.ZipFile(path)
    opf_path = ET.fromstring(z.read("META-INF/container.xml")).find(".//{*}rootfile").get("full-path")
    base = posixpath.dirname(opf_path)
    opf = ET.fromstring(z.read(opf_path))
    j = lambda h: posixpath.normpath(posixpath.join(base, h)) if base else posixpath.normpath(h)
    meta = {}
    for el in opf.find("{*}metadata"):
        n = _local(el.tag)
        if n in ("title", "creator", "language") and n not in meta and (el.text or "").strip():
            meta[n] = el.text.strip()
    manifest = {i.get("id"): i for i in opf.find("{*}manifest")}
    spine_el = opf.find("{*}spine")
    spine = [j(manifest[r.get("idref")].get("href")) for r in spine_el if r.get("idref") in manifest]

    # 目录：EPUB3 nav 或 EPUB2 NCX
    toc = []
    nav = next((i for i in manifest.values() if "nav" in (i.get("properties") or "").split()), None)
    if nav is not None:
        nav_path = j(nav.get("href"))
        root = ET.fromstring(z.read(nav_path))
        navs = [n for n in root.iter() if _local(n.tag) == "nav"]
        tocnav = next((n for n in navs if "toc" in " ".join(v for k, v in n.attrib.items() if k.endswith("type"))), navs[0] if navs else None)
        if tocnav is not None:
            for a in tocnav.iter():
                if _local(a.tag) == "a" and a.get("href"):
                    toc.append(("".join(a.itertext()).strip(), posixpath.normpath(posixpath.join(posixpath.dirname(nav_path), a.get("href")))))
    if not toc and spine_el.get("toc") in manifest:
        ncx_path = j(manifest[spine_el.get("toc")].get("href"))
        root = ET.fromstring(z.read(ncx_path))
        for np_ in root.iter():
            if _local(np_.tag) == "navPoint":
                label = next(("".join(t.itertext()).strip() for t in np_.iter() if _local(t.tag) == "text"), "")
                src = next((c.get("src") for c in np_ if _local(c.tag) == "content"), None)
                if src: toc.append((label, posixpath.normpath(posixpath.join(posixpath.dirname(ncx_path), src))))

    # 封面图
    cover = None
    cid = next((m.get("content") for m in opf.find("{*}metadata") if _local(m.tag) == "meta" and m.get("name") == "cover"), None)
    citem = manifest.get(cid) if cid else next((i for i in manifest.values() if "cover-image" in (i.get("properties") or "")), None)
    if citem is not None and (citem.get("media-type") or "").startswith("image/"):
        cover = (z.read(j(citem.get("href"))), posixpath.splitext(citem.get("href"))[1].lower() or ".jpg")

    # 按目录切：每个目录条目从它指向的文件（及锚点）开始，到下一个条目为止
    anchors = {}
    for _, href in toc:
        f, _, frag = href.partition("#")
        if frag: anchors.setdefault(f, set()).add(frag)
    starts = {}
    for i, (title, href) in enumerate(toc):
        f, _, frag = href.partition("#")
        starts.setdefault((f, frag or None), i)
    sections = [{"title": "", "text": ""}]          # 第一个目录条目之前的东西（封面、扉页…）
    for f in spine:
        try:
            raw = z.read(f).decode("utf-8", "replace")
        except KeyError:
            continue
        p = _Text(anchors.get(f, set())); p.feed(raw)
        txt = "".join(p.out)
        if (f, None) in starts:
            sections.append({"title": toc[starts[(f, None)]][0], "text": ""})
        for piece in re.split(r"\n\x00([^\x00]*)\x00\n", txt):
            if (f, piece) in starts and piece:
                sections.append({"title": toc[starts[(f, piece)]][0], "text": ""})
            else:
                sections[-1]["text"] += "\n\n" + piece
    for s in sections: s["text"] = clean(s["text"])
    if not toc:   # 没有目录：每个 spine 文件当一节
        sections = []
        for f in spine:
            p = _Text(set()); p.feed(z.read(f).decode("utf-8", "replace"))
            sections.append({"title": "", "text": clean("".join(p.out))})
    sections = [s for s in sections if s["text"] or s["title"]]
    return {"meta": meta, "sections": sections, "has_toc": bool(toc), "paged": False, "cover": cover}


def pdf_page_text(t):
    lines = [l.strip() for l in t.replace("\r", "").split("\n")]
    # 去掉页首页尾单独的页码（12、- 12 -、xii）
    num = re.compile(r"^[-–—\s]*([0-9]{1,4}|[ivxlcdm]{1,6})[-–—\s]*$", re.I)
    while lines and (not lines[0] or num.match(lines[0])): lines.pop(0)
    while lines and (not lines[-1] or num.match(lines[-1])): lines.pop()
    out = ""
    for l in lines:
        if not l:
            out += "\n\n"; continue
        if not out or out.endswith("\n"):
            out += l
        elif out.endswith("-") and re.match(r"[a-zäöüßàâçéèêëîïôûùÿœæ]", l):
            out = out[:-1] + l                                   # 行尾连字符
        elif len(out.rsplit("\n", 1)[-1]) < 50 and not re.search(r"[.!?:,;»\"”…]$", out):
            out += "\n\n" + l                                   # 短行（章节标题）单独成段
        else:
            out += " " + l                                       # 段内换行
    return clean(out)


def read_pdf(path):
    from pypdf import PdfReader
    r = PdfReader(path)
    meta = {}
    if r.metadata:
        if r.metadata.title: meta["title"] = r.metadata.title
        if r.metadata.author: meta["creator"] = r.metadata.author
    try:
        labels = r.page_labels
    except Exception:
        labels = []
    pages = []
    for i, pg in enumerate(r.pages):
        lab = labels[i] if i < len(labels) else ""
        num = int(lab) if lab.isdigit() else i + 1
        pages.append({"page": num, "text": pdf_page_text(pg.extract_text() or "")})
    if sum(len(p["text"]) for p in pages) < 200 * max(1, len(pages) // 10):
        sys.exit("这个 PDF 几乎没有可提取的文字（可能是扫描版）。请换成 EPUB，或能复制文字的 PDF。")
    # 句子跨页：把上一页末尾没说完的半句挪到下一页开头
    for a, b in zip(pages, pages[1:]):
        m = re.search(r"[.!?…»”\"]\s+(?=[^.!?…»”\"]*$)", a["text"])
        if a["text"] and not re.search(r"[.!?…»”\":]\s*$", a["text"]) and m:
            b["text"] = a["text"][m.end():] + " " + b["text"]
            a["text"] = a["text"][:m.end()].strip()
    outline = []
    try:
        def walk(items):
            for it in items:
                if isinstance(it, list): walk(it)
                else: outline.append((it.title, r.get_destination_page_number(it)))
        walk(r.outline)
    except Exception:
        outline = []
    return {"meta": meta, "pages": pages, "outline": outline, "paged": True, "cover": None}


def read_txt(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return {"meta": {}, "text": clean(raw.decode(enc)), "paged": False, "cover": None}
        except UnicodeDecodeError:
            continue


def paginate(text, first_page):
    """没有页码的文本：在段落边界切成约 PAGE_CHARS 字的「页」。"""
    pages, cur = [], ""
    for para in [p.strip() for p in text.split("\n\n") if p.strip()]:
        if cur and len(cur) + len(para) > PAGE_CHARS:
            pages.append(cur); cur = ""
        cur = (cur + "\n\n" + para).strip()
    if cur: pages.append(cur)
    return [{"page": first_page + i, "text": t} for i, t in enumerate(pages)]


# ====================================================================== Claude
_client = None


def client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic(max_retries=6)
    return _client


class OutOfTime(Exception):
    pass


def use_subscription():
    """有 CLAUDE_CODE_OAUTH_TOKEN（Claude 会员令牌）就用会员额度，通过 Claude Code 命令行调用；否则用 API 密钥。"""
    return bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"))


def ask_json_cli(system, user, schema):
    """用 Claude 会员：claude -p 命令行，关掉所有工具，只要结构化 JSON。"""
    import tempfile
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    # 令牌很长，终端里会折行，复制时常常带进换行和空格：全部去掉
    env["CLAUDE_CODE_OAUTH_TOKEN"] = re.sub(r"\s+", "", env.get("CLAUDE_CODE_OAUTH_TOKEN", ""))
    cmd = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(schema),
           "--model", MODEL, "--effort", EFFORT, "--system-prompt", system,
           "--tools", "", "--strict-mcp-config", "--no-session-persistence"]
    errors = 0
    while True:
        with tempfile.TemporaryDirectory() as tmp:        # 空目录里运行，不读仓库里的任何设置
            r = subprocess.run(cmd, input=user, capture_output=True, text=True, cwd=tmp, env=env, timeout=3600)
        try:
            out = json.loads(r.stdout)
        except ValueError:
            out = {"is_error": True, "result": (r.stdout + r.stderr)[-500:]}
        if not out.get("is_error") and out.get("structured_output") is not None:
            return out["structured_output"]
        msg = str(out.get("result") or out.get("subtype") or r.stderr)[-500:]
        if re.search(r"limit|quota|额度|429|overloaded", msg, re.I):
            # 会员额度用完：等一会儿再试，直到额度恢复或这一轮时间用完（时间到了会自动续跑）
            log(f"  ⏸ 会员额度暂时用完，15 分钟后再试：{msg[:200]}")
            for _ in range(15):
                if out_of_time(): raise OutOfTime()
                time.sleep(60)
            continue
        errors += 1
        if errors >= 3:
            raise RuntimeError(f"Claude 命令行出错：{msg}")
        log(f"  ⚠️ 出错，重试：{msg[:200]}")
        time.sleep(20 * errors)


def ask_json(system, user, schema, max_tokens=32000):
    """调用 Claude，返回符合 schema 的 JSON。API 模式下被拒答时服务器自动换模型重试（fallbacks）。"""
    if use_subscription():
        return ask_json_cli(system, user, schema)
    with client().beta.messages.stream(
        model=MODEL,
        max_tokens=max_tokens,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        thinking={"type": "adaptive"},
        output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}},
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user}],
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason == "refusal":
        raise RuntimeError(f"Claude 拒绝了这次请求：{getattr(msg, 'stop_details', None)}")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("输出太长被截断（max_tokens）")
    text = "".join(b.text for b in msg.content if b.type == "text")
    return json.loads(text)


def obj(props, req=None):
    return {"type": "object", "properties": props, "required": req or list(props), "additionalProperties": False}


S = {"type": "string"}

FIND_HEADINGS_SCHEMA = obj({"starts": {"type": "array", "items": obj({"id": {"type": "integer"}, "title": S})}})

CLASSIFY_SCHEMA = obj({
    "lang": {"type": "string", "enum": ["de", "fr", "other"]},
    "title": S, "author": S, "zh": S, "tag": S, "note": S,
    "sections": {"type": "array", "items": obj({
        "index": {"type": "integer"},
        "kind": {"type": "string", "enum": ["chapter", "extra", "skip"]},
        "label": S, "orig_title": S, "zh_title": S})},
})

PAGE_SCHEMA = obj({
    "page_title_zh": S,
    "sentences": {"type": "array", "items": obj({
        "text": S, "zh": S,
        "vocab": {"type": "array", "items": obj({"word": S, "gloss": S})},
        "note": S})},
})


def find_headings(candidates):
    """没有目录时：从候选行里挑出章节开头。candidates = [(id, 文字片段)]"""
    listing = "\n".join(f"[{i}] {t}" for i, t in candidates)
    res = ask_json(
        "你在帮读书会整理一本外语书的结构。给你的是书里的若干片段（每个片段前有编号），"
        "找出哪些片段是「新的一章（或前言、后记等独立部分）」的开头。"
        "章节标题通常像 Chapitre 3 / Kapitel 3 / III / 3，或单独一行的短标题。"
        "页眉、页码、目录页里的条目都不算。按出现顺序返回编号和标题（标题照抄原文）。",
        listing, FIND_HEADINGS_SCHEMA, max_tokens=16000)
    return [(s["id"], s["title"]) for s in res["starts"]]


def classify(meta, sections, filename):
    listing = "\n\n".join(
        f"[{i}] 目录标题：{s['title'] or '（无）'} · {len(s['text'])} 字符\n开头：{s['text'][:300]}"
        for i, s in enumerate(sections))
    return ask_json(
        "你在帮一个中文德语/法语读书会把一本书录入线上图书馆。根据文件信息和各部分的开头，判断：\n"
        "- lang：书的语言（de 德语 / fr 法语 / other 其他）\n"
        "- title / author：原文书名和作者（以文件元数据为准，缺失时从内容推断）\n"
        "- zh：常用的中文译名；tag：两到四个字的类型（如 童话、小说、心理学）；note：书架卡片上一句话中文简介（30 字以内）\n"
        "- sections：每一部分的 kind：\n"
        "  chapter = 正文的一章；extra = 值得精读但不算编号章节的部分（前言、序、后记、尾声等，label 填「前言」「后记」之类的中文）；\n"
        "  skip = 不需要精读的部分（封面、扉页、版权页、目录、献词、致谢、出版社广告、注释、书目、作者简介等）。\n"
        "  orig_title：这一部分的原文标题（没有就根据内容拟一个简短原文标题，章节号不要写进标题）；zh_title：中文标题。\n"
        "  如果一部分只是「第一部」这样的分隔页而没有正文，标 skip。",
        f"文件名：{filename}\n元数据：{json.dumps(meta, ensure_ascii=False)}\n\n{listing}",
        CLASSIFY_SCHEMA, max_tokens=32000)


STYLE = {
    "de": dict(
        name="德语", abbr="词条里用 jdn. / jdm. / jds. / etw. 表示「某人（四格/三格/二格）/ 某物」，标出支配的格，如 sich auf etw. (A) konzentrieren。",
        noun="名词带冠词和复数词尾：die Mietwohnung, -en；der Vermieter, -。强变化/不规则动词写出过去式和过去分词：verbieten (verbot, verboten)。",
        grammar="时态（现在完成时、过去时、过去完成时、第一/第二虚拟式）、格与介词、从句语序、可分动词、被动态、关系从句、语气词等。",
        example='''[11, "Aber wir wohnten in einer Mietwohnung und unser Vermieter hatte Hunde einfach verboten.",
 "可是我们住在租来的房子里，房东干脆禁止养狗。",
 [["die Mietwohnung, -en", "出租公寓"], ["der Vermieter, -", "房东"], ["verbieten (verbot, verboten)", "禁止"]],
 "<b>einfach</b> 作语气词：“干脆、就是”，带点无奈。"],
[83, "Außerdem hatte ich noch dreißig Euro für die drei Tricks erhalten, die ich dem Mischling beigebracht hatte.",
 "另外我教会这只混种狗三个本领，又拿到了三十欧。",
 [["erhalten", "得到"], ["jdm. etw. beibringen", "教会某人某事"]],
 "<b>die 关系从句</b>：die drei Tricks, die ich dem Mischling beigebracht hatte；jdm. etw. beibringen。"]'''),
    "fr": dict(
        name="法语", abbr="词条里用 qn / qch 表示「某人 / 某物」，标出介词搭配，如 conseiller à qn de faire qch。",
        noun="名词带冠词并标阴阳性：le mouton (m.)；l'image (f.)。不规则动词写出不定式和过去分词：vivre (vécu)；形容词有特殊阴性时写出：vieux, vieille。",
        grammar="时态（复合过去时、未完成过去时、简单过去时 passé simple、愈过去时、虚拟式、条件式）、代词位置与 en / y、过去分词配合、关系代词、ne...que 等否定结构、省音与连诵等。",
        example='''[9, "Lorsque j'avais six ans j'ai vu, une fois, une magnifique image.",
 "我六岁的时候，有一次看到过一幅精彩的图画。",
 [["lorsque", "当……时"], ["une fois", "有一次"], ["l'image (f.)", "图画"]],
 "<b>未完成过去时 vs 复合过去时</b>：j'avais 描述背景状态，j'ai vu 表示一次性的动作。"],
[10, "Les grandes personnes m'ont conseillé de laisser de côté les dessins de serpents boas.",
 "大人们劝我把这些蟒蛇的图画放到一边。",
 [["conseiller à qn de faire qch", "建议某人做某事"], ["laisser de côté", "搁置，放到一边"]],
 "<b>m'ont conseillé</b>：me 是间接宾语（conseiller <i>à</i> qn），所以过去分词不配合。"]'''),
}


def page_system(lang):
    s = STYLE[lang]
    return f"""你在为一个中文读书会制作{s['name']}原著的「逐句精读」笔记，读者大约是 B1 水平的中国学习者。

给你一页原文。请把这一页**完整**地切成句子，一句都不要漏，也不要改写原文：
- text：原句，逐字照抄（保留标点、引号；只去掉章节标题、页眉、页码、脚注编号这类不属于正文的东西）。很长的句子可以在分号或冒号处拆开。
- zh：自然、准确的中文翻译。
- vocab：这句里值得学的 1–4 个词或搭配（太基础的词不要），每条 word + gloss（简短中文释义）。
  {s['noun']}
  {s['abbr']}
- note：一条简短的语法或用法讲解，用中文，格式是「<b>要点</b>：解释」，可以用 <b> 和 <i> 标签，不要用别的 HTML。
  优先讲这句里最值得注意的点：{s['grammar']}
- page_title_zh：给这一页起一个中文小标题（4–10 个字，概括这页发生的事）。

如果这一页开头是上一句的后半截，也把它当作一句处理。

参考（这是最终页面里的数据格式，[页码, 原句, 翻译, 词汇, 讲解]）：
{s['example']}"""


# ====================================================================== 书的信息
def slugify(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:40].strip("-")


def sitegen():
    """载入 src/site.py（文件名和标准库 site 重名，所以按路径载入）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("sitegen", os.path.join(ROOT, "src", "site.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def ingest(path):
    fname = os.path.basename(path)
    stem, ext = os.path.splitext(fname)
    ext = ext.lower()
    log(f"📖 拆书：{fname}")
    if ext == ".epub":
        book = read_epub(path)
    elif ext == ".pdf":
        book = read_pdf(path)
    elif ext == ".txt":
        book = read_txt(path)
    else:
        sys.exit(f"不支持的格式 {ext}（支持 {' '.join(EXTS)}）")

    # ---- 切成「部分」sections：[{title, text}] 或（PDF）[{title, pages}]
    if ext == ".pdf":
        pages = book["pages"]
        starts = [(p, t) for t, p in book["outline"] if p is not None]
        if len(starts) < 2:
            cands = [(i, pg["text"][:200].replace("\n", " ")) for i, pg in enumerate(pages) if pg["text"]]
            starts = [(i, t) for i, t in find_headings(cands)]
        starts = sorted({p: t for p, t in starts}.items())
        if not starts or starts[0][0] > 0: starts = [(0, "")] + starts
        sections = []
        for k, (p, t) in enumerate(starts):
            end = starts[k + 1][0] if k + 1 < len(starts) else len(pages)
            pg = [x for x in pages[p:end] if x["text"]]
            sections.append({"title": t, "text": "\n\n".join(x["text"] for x in pg), "pages": pg})
    elif ext == ".txt" or not book.get("has_toc"):
        text = book["text"] if ext == ".txt" else "\n\n".join(s["text"] for s in book["sections"])
        paras = [p.strip() for p in text.split("\n\n") if p.strip()]
        cands = [(i, p[:80]) for i, p in enumerate(paras) if len(p) < 120]
        heads = dict(find_headings(cands)) if cands else {}
        sections = [{"title": "", "text": ""}]
        for i, p in enumerate(paras):
            if i in heads:
                sections.append({"title": heads[i], "text": ""})
                continue
            sections[-1]["text"] += "\n\n" + p
        for s in sections: s["text"] = s["text"].strip()
        sections = [s for s in sections if s["text"]]
    else:
        sections = book["sections"]
    # 很短的部分（「第一部」之类的分隔页）并到下一部分
    merged = []
    for s in sections:
        if merged and len(merged[-1]["text"]) < 300 and not merged[-1].get("pages"):
            s = {**s, "text": (merged[-1]["text"] + "\n\n" + s["text"]).strip(), "title": s["title"] or merged[-1]["title"]}
            merged.pop()
        merged.append(s)
    sections = merged
    if not sections:
        sys.exit("没能从文件里读出正文。")

    info = classify(book["meta"], sections, fname)
    if info["lang"] not in ("de", "fr"):
        sys.exit(f"这本书看起来不是德语或法语（识别为 {info['lang']}），先不处理。")

    # ---- 文件夹名 / 页面前缀：优先用上传的文件名，方便提前设好密码
    existing = {os.path.basename(os.path.dirname(f)) for f in glob.glob(os.path.join(BOOKS, "*", "book.json"))}
    slug = slugify(stem) if len(stem) <= 30 and " -- " not in stem else ""
    slug = slug or slugify(info["title"]) or "book"
    # 书架上已有同名的书（占位、还没章节）：补进那一本，不新建
    for f in glob.glob(os.path.join(BOOKS, "*", "book.json")):
        ob = json.load(open(f, encoding="utf-8"))
        if slugify(ob.get("title", "")) == slugify(info["title"]):
            slug = os.path.basename(os.path.dirname(f)); break
    old = {}
    # 书架上已经有这本书的占位（同名文件夹、还没有任何章节）：沿用它的月份、中文名、封面等
    if slug in existing and not glob.glob(os.path.join(BOOKS, slug, "*.js")) \
            and not os.path.exists(os.path.join(BOOKS, slug, "source.json")):
        old = json.load(open(os.path.join(BOOKS, slug, "book.json"), encoding="utf-8"))
    else:
        base, k = slug, 2
        while slug in existing:
            slug = f"{base}-{k}"; k += 1
    prefix = old.get("prefix") or re.sub(r"[^a-z0-9]", "", slug)[:20] or "book"
    d = os.path.join(BOOKS, slug)
    os.makedirs(d, exist_ok=True)

    kept = [(sections[x["index"]], x) for x in info["sections"]
            if x["kind"] != "skip" and 0 <= x["index"] < len(sections) and sections[x["index"]]["text"]]
    if not kept:
        sys.exit("没有识别出需要精读的章节。")
    chapters, src_chapters, next_page = [], [], 1
    for n, (sec, x) in enumerate(kept, 1):
        pages = sec.get("pages") or paginate(sec["text"], next_page)
        next_page = pages[-1]["page"] + 1
        ch = {info["lang"]: x["orig_title"], "zh": x["zh_title"], "page": pages[0]["page"]}
        if x["kind"] == "extra": ch["label"] = x["label"] or "附录"
        chapters.append(ch)
        src_chapters.append({"n": n, "pages": [[p["page"], p["text"]] for p in pages]})

    b = {"lang": info["lang"], "month": datetime.date.today().strftime("%Y-%m"),
         "zh": info["zh"], "title": info["title"], "author": info["author"], "tag": info["tag"], "note": info["note"],
         "color": COLORS[sum(map(ord, slug)) % len(COLORS)], "prefix": prefix,
         "speak_word": info["title"], "chapters": chapters}
    for k in ("month", "zh", "tag", "note", "color", "book_cover", "cover", "speak_word", "password", "password_secret", "palette", "legacy"):
        if old.get(k) and not (k == "note" and re.search(r"准备中|敬请期待", old[k])):   # 占位简介不要沿用
            b[k] = old[k]
    if book.get("cover") and not b.get("book_cover"):
        data, cext = book["cover"]
        rel = f"img/{slug}{cext if cext in ('.jpg', '.jpeg', '.png', '.webp', '.gif') else '.jpg'}"
        open(os.path.join(ROOT, rel), "wb").write(data)
        b["book_cover"] = rel
    json.dump(b, open(os.path.join(d, "book.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    json.dump({"chapters": src_chapters}, open(os.path.join(d, "source.json"), "w", encoding="utf-8"), ensure_ascii=False)
    npages = sum(len(c["pages"]) for c in src_chapters)
    summary(f"### 📖 {b['zh']}《{b['title']}》 · {b['author']}\n"
            f"- 语言：{'法语' if b['lang'] == 'fr' else '德语'}，文件夹 `src/books/{slug}/`\n"
            f"- 识别出 {len(chapters)} 个部分、约 {npages} 页：" +
            "、".join((c.get("label") or f"第{i}章") + f" {c[b['lang']]}" for i, c in enumerate(chapters, 1)) + "\n"
            f"- 页面密码：**`{sitegen().password(b)[0]}`**（书名首字母 + 年月；要改就在 book.json 里加 \"password\"）")
    return slug


# ====================================================================== 写笔记
def load_book(slug):
    b = json.load(open(os.path.join(BOOKS, slug, "book.json"), encoding="utf-8"))
    b["slug"] = slug
    return b


def data_path(b, n):
    return os.path.join(BOOKS, b["slug"], f"{'chapitre' if b.get('lang') == 'fr' else 'kapitel'}{n}.js")


def norm(s):
    return re.sub(r"[^\w]", "", s.lower())


def note_page(b, page, text):
    user = f"书：{b['title']}（{b['author']}）\n页码：{page}\n\n原文：\n{text}"
    for attempt in range(3):
        res = ask_json(page_system(b["lang"]), user, PAGE_SCHEMA)
        got = norm("".join(s["text"] for s in res["sentences"]))
        want = norm(text)
        if want and len(got) >= 0.85 * len(want):
            return res
        log(f"  第 {page} 页只覆盖了 {len(got) * 100 // max(1, len(want))}% 原文，重试")
    return res


def js_str(s):
    return json.dumps(s, ensure_ascii=False)


def write_chapter(b, n, pages, results):
    ch = b["chapters"][n - 1] if n <= len(b["chapters"]) else {}
    word = "Chapitre" if b.get("lang") == "fr" else "Kapitel"
    pg = "p." if b.get("lang") == "fr" else "S."
    title = ch.get(b.get("lang"), "") or ch.get("de", "")
    head = f"// {b['title']} — {word} {n}: {title} ({pg} {pages[0][0]}–{pages[-1][0]})\n"
    titles = ",\n".join(f"  {p}: {js_str(r['page_title_zh'])}" for (p, _), r in zip(pages, results) if r["sentences"])
    rows = []
    for (p, _), r in zip(pages, results):
        for s in r["sentences"]:
            vocab = ", ".join(f"[{js_str(v['word'])}, {js_str(v['gloss'])}]" for v in s["vocab"])
            rows.append(f"[{p}, {js_str(s['text'])},\n {js_str(s['zh'])},\n [{vocab}],\n {js_str(s['note'])}]")
    out = head + "const PAGE_TITLES = {\n" + titles + "\n};\nconst data = [\n" + ",\n".join(rows) + "\n];\n"
    open(data_path(b, n), "w", encoding="utf-8").write(out)
    return sum(len(r["sentences"]) for r in results)


def git(*args, check=True):
    return subprocess.run(["git", *args], cwd=ROOT, check=check, capture_output=True, text=True)


def commit(msg):
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    git("add", "-A")
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        return
    git("commit", "-m", msg)
    for i in range(4):
        if git("push", check=False).returncode == 0:
            return
        git("pull", "--rebase", check=False)
        time.sleep(3 * (i + 1))
    raise RuntimeError("推送失败")


def password_ok(b):
    pw, how = sitegen().password(b)
    return bool(pw), how


def publish(b, files):
    ok, name = password_ok(b)
    if ok and files:
        subprocess.run([sys.executable, os.path.join(ROOT, "src", "site.py"), "build", *files], cwd=ROOT, check=True)
    subprocess.run([sys.executable, os.path.join(ROOT, "src", "site.py"), "pages"], cwd=ROOT, check=True)
    return ok, name


def out_of_time():
    return MAX_MINUTES and (time.time() - START) / 60 > MAX_MINUTES


def notes(slug):
    """给一本书写完所有还没写的章节。返回 True = 这本书写完了。"""
    b = load_book(slug)
    src_path = os.path.join(BOOKS, slug, "source.json")
    if not os.path.exists(src_path):
        return True
    src = json.load(open(src_path, encoding="utf-8"))
    for ch in src["chapters"]:
        n, pages = ch["n"], ch["pages"]
        if os.path.exists(data_path(b, n)):
            continue
        if out_of_time():
            return False
        log(f"✍️  {b['zh']} 第 {n} 部分：{len(pages)} 页")
        try:
            with cf.ThreadPoolExecutor(WORKERS) as ex:
                results = list(ex.map(lambda pt: note_page(b, pt[0], pt[1]), pages))
        except OutOfTime:
            return False
        cnt = write_chapter(b, n, pages, results)
        ok, name = publish(b, [data_path(b, n)])
        log(f"  ✓ {cnt} 句" + ("，已加密发布" if ok else f"（缺密码：{name}，暂不发布）"))
        commit(f"自动精读：{b['zh']} 第 {n} 部分（{cnt} 句）")
    os.remove(src_path)          # 原文已经全部变成精读数据，删掉拆书时的中间文件
    ok, name = password_ok(b)
    summary(f"✅ **{b['zh']}** 全部写完。" + ("" if ok else
            f"\n\n⚠️ 缺密码（{name}），章节页面还没发布。"))
    commit(f"自动精读：{b['zh']} 完成")
    return True


def run():
    os.makedirs(UPLOADS, exist_ok=True)
    for f in sorted(os.listdir(UPLOADS)):
        p = os.path.join(UPLOADS, f)
        if not f.lower().endswith(EXTS):
            continue
        slug = ingest(p)
        os.remove(p)             # 上传的原书拆完就删掉，只留拆好的文本（写完笔记后也会删）
        publish(load_book(slug), [])     # 先在书架上点亮这本书（显示「即将开始」）
        commit(f"自动拆书：{f} → src/books/{slug}")
    pending = [os.path.basename(os.path.dirname(p)) for p in sorted(glob.glob(os.path.join(BOOKS, "*", "source.json")))]
    left = [s for s in pending if not notes(s)]
    if left:
        summary(f"⏳ 时间到了，还剩：{', '.join(left)}。会自动接着跑。")
        open(os.path.join(ROOT, ".autonotes-continue"), "w").close()


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "run": run()
    elif len(sys.argv) >= 3 and sys.argv[1] == "ingest": ingest(sys.argv[2])
    elif len(sys.argv) >= 3 and sys.argv[1] == "notes": notes(sys.argv[2])
    else: print(__doc__)
