#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""epub_kindle.py — 中文 EPUB / Kindle 精排工具。

子命令：
  inspect   体检：版本、nav/NCX/封面、注释错链、CSS 风险、图片、体积
  fix       重排：正文夹注 -> 书末注释；修错链；补 EPUB3 结构；套用 CSS
  check     校验：ZIP/链接/注释闭环/正文完整性/可选 EPUBCheck
  epubcheck 运行 EPUBCheck（可自动安装到 skill 的 tools/）
  kindle    调 Calibre 转 AZW3

原则：只输出摘要，不把书正文打印到终端。
"""
import argparse
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

try:
    from lxml import etree
except ImportError:
    sys.exit("缺少 lxml：python -m pip install lxml")

try:
    from PIL import Image
except ImportError:
    Image = None

XHTML = "http://www.w3.org/1999/xhtml"
EPUB = "http://www.idpf.org/2007/ops"
OPF = "http://www.idpf.org/2007/opf"
DC = "http://purl.org/dc/elements/1.1/"
NCX = "http://www.daisy.org/z3986/2005/ncx/"
XML = "http://www.w3.org/XML/1998/namespace"
XLINK = "http://www.w3.org/1999/xlink"
NS = {"x": XHTML, "epub": EPUB, "opf": OPF, "dc": DC, "ncx": NCX}
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp")
NOTE_CSS = """
/* endnotes */
.endnotes h1 { font-size: 1.6em; text-align: center; margin: 1.2em 0 1em; }
.endnotes h2 { font-size: 1.15em; text-align: left; margin: 1.4em 0 0.6em; }
p.endnote { margin: 0.55em 0; text-indent: 0; font-size: 0.92em; line-height: 1.5; text-align: left; }
p.endnote a.num { font-weight: bold; margin-right: 0.35em; }
sup.note-ref { font-size: 0.7em; line-height: 0; vertical-align: super; }
sup.note-ref a { text-decoration: none; color: inherit; }
"""


def q(ns, tag):
    return f"{{{ns}}}{tag}"


def local(el):
    return el.tag.split("}")[-1]


def text_of(el):
    return "".join(el.itertext()).strip()


def clean(s):
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = re.sub(r" {2,}", " ", s)
    return s.strip()


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_attr(el, ns, name, default=None):
    return el.get(q(ns, name), default)


# ---------------------------------------------------------------- 基础读写
def find_opf(root):
    container = root / "META-INF" / "container.xml"
    if container.exists():
        try:
            tree = etree.parse(str(container))
            for el in tree.getroot().iter():
                if local(el) == "rootfile" and el.get("full-path"):
                    return el.get("full-path")
        except etree.XMLSyntaxError:
            pass
    opfs = list(root.rglob("*.opf"))
    if not opfs:
        raise SystemExit("不是有效 EPUB：找不到 OPF")
    return opfs[0].relative_to(root).as_posix()


def flatten_opf_dir(build, opf_path):
    """把 OPF 所在目录提到根，使 manifest href 可直接相对根解析。

    Calibre 书多为根级 OPF，部分商业书是 OEBPS/；不扁平化时所有
    `build / href` 都会找不到文件。扁平化后同步改写 container.xml。
    """
    base = posixpath.dirname(opf_path)
    if not base:
        return opf_path
    try:
        items = manifest(parse_opf(build, opf_path).getroot())
        if any((it.get("href") or "").startswith("../") for it in items.values()):
            print(f"警告: {opf_path} 的 manifest 含 ../ 路径，跳过扁平化", file=sys.stderr)
            return opf_path
    except Exception:
        pass
    src = build / base
    if not src.is_dir():
        return opf_path
    for entry in list(src.iterdir()):
        dst = build / entry.name
        if dst.exists():
            if dst.is_dir() and entry.is_dir():
                for sub in list(entry.iterdir()):
                    shutil.move(str(sub), str(dst / sub.name))
                entry.rmdir()
                continue
            raise SystemExit(f"无法扁平化: {dst} 已存在")
        shutil.move(str(entry), str(dst))
    shutil.rmtree(src, ignore_errors=True)
    new_opf = posixpath.basename(opf_path)
    container = build / "META-INF" / "container.xml"
    if container.exists():
        tree = etree.parse(str(container))
        changed = False
        for el in tree.getroot().iter():
            if local(el) == "rootfile" and el.get("full-path") == opf_path:
                el.set("full-path", new_opf)
                changed = True
        if changed:
            container.write_bytes(etree.tostring(tree, encoding="utf-8", xml_declaration=True))
    return new_opf


def parse_opf(build, opf_path):
    tree = etree.parse(str(build / opf_path))
    return tree


def manifest(opf_root):
    mf = opf_root.find(q(OPF, "manifest"))
    if mf is None:
        raise SystemExit("OPF 缺少 manifest")
    return {it.get("id"): it for it in mf.findall(q(OPF, "item"))}


def spine(items, opf_root):
    sp = opf_root.find(q(OPF, "spine"))
    out = []
    for ref in sp.findall(q(OPF, "itemref")):
        it = items.get(ref.get("idref"))
        if it is not None:
            out.append({"idref": ref.get("idref"), "href": it.get("href"), "media": it.get("media-type")})
    return out


def parse_xhtml(path):
    return etree.parse(str(path))


def write_xhtml(tree, path):
    path.write_bytes(etree.tostring(tree, encoding="utf-8", xml_declaration=True))


def extract_epub(book, build):
    if build.exists():
        shutil.rmtree(build, ignore_errors=True)
    build.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(book) as z:
        z.extractall(build)


def pack_epub(build, out):
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        zi = zipfile.ZipInfo("mimetype", date_time=(2026, 1, 1, 0, 0, 0))
        zi.compress_type = zipfile.ZIP_STORED
        zi.external_attr = 0o644 << 16
        z.writestr(zi, "application/epub+zip")
        for path in sorted(build.rglob("*")):
            if not path.is_file() or path.name == "mimetype":
                continue
            rel = path.relative_to(build).as_posix()
            info = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, path.read_bytes())


def rel_href(target, start_dir):
    return posixpath.relpath(target, start_dir or ".")


MEDIA_BY_EXT = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml"}


def sniff_image_ext(path):
    try:
        data = path.read_bytes()[:512]
    except OSError:
        return None
    if data.startswith(b"\x89PNG"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"GIF8"):
        return ".gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    if b"<svg" in data[:512]:
        return ".svg"
    return None


def normalize_image_extensions(build, items):
    """Calibre 书里常见 .jpg 实际是 PNG：改名并同步 manifest/引用，过 EPUBCheck。"""
    changed = []
    for it in list(items.values()):
        media = it.get("media-type") or ""
        href = it.get("href") or ""
        if not media.startswith("image/") or not href:
            continue
        p = build / href
        if not p.exists():
            continue
        actual = sniff_image_ext(p)
        ext = os.path.splitext(href)[1].lower()
        if not actual or actual == ext:
            continue
        new_href = href[: -len(ext)] + actual
        target = build / new_href
        if target.exists():
            target.unlink()
        p.rename(target)
        it.set("href", new_href)
        it.set("media-type", MEDIA_BY_EXT[actual])
        old_base = posixpath.basename(href)
        new_base = posixpath.basename(new_href)
        for f in (list(build.rglob("*.xhtml")) + list(build.rglob("*.html"))
                  + list(build.rglob("*.css"))):
            t = f.read_text(encoding="utf-8", errors="replace")
            if old_base in t:
                f.write_text(t.replace(old_base, new_base), encoding="utf-8")
        changed.append((href, new_href))
    return changed


def declare_svg_items(build, items):
    """内嵌 <svg> 的 XHTML 在 EPUB3 manifest 里要声明 properties=svg。"""
    for it in items.values():
        if it.get("media-type") not in ("application/xhtml+xml", "text/html"):
            continue
        p = build / (it.get("href") or "")
        if not p.exists():
            continue
        t = p.read_text(encoding="utf-8", errors="replace")
        if "<svg" in t:
            props = (it.get("properties") or "").split()
            if "svg" not in props:
                it.set("properties", " ".join(props + ["svg"]))


def normalize_epub3(build, items):
    """EPUB2→3 收尾：统一 HTML5 DOCTYPE，去掉 res:// 远程字体。"""
    for it in items.values():
        href = it.get("href") or ""
        media = it.get("media-type") or ""
        if not href:
            continue
        p = build / href
        if not p.exists():
            continue
        if media in ("application/xhtml+xml", "text/html"):
            t = p.read_text(encoding="utf-8", errors="replace")
            new = re.sub(r"<!DOCTYPE[^>]*>", "<!DOCTYPE html>", t, count=1, flags=re.I)
            if new != t:
                p.write_text(new, encoding="utf-8", newline="\n")
        elif media == "text/css":
            t = p.read_text(encoding="utf-8", errors="replace")
            new = re.sub(r"@font-face\s*\{[^}]*\}",
                         lambda m: "" if "res://" in m.group(0) else m.group(0),
                         t, flags=re.I)
            if new != t:
                p.write_text(new, encoding="utf-8", newline="\n")


def work_dir(book, kind):
    """在可写的当前目录下建临时工作目录，避免 Calibre 书库/系统临时目录的 ACL 问题。"""
    base = Path.cwd() / ".epub_kindle_tmp"
    base.mkdir(exist_ok=True)
    target = base / f"{book.stem}.{kind}"
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir()
    return target


def lang_of(opf_root):
    el = opf_root.find(f".//{q(DC, 'language')}")
    lang = (el.text or "").strip() if el is not None else ""
    if lang.lower().startswith("zh"):
        return lang if len(lang) > 2 else "zh-CN"
    return lang or "zh-CN"


# ---------------------------------------------------------------- 注释识别
def is_type(el, name):
    return name in (el.get(q(EPUB, "type")) or "").split()


def is_footnote_aside(el):
    if local(el) != "aside":
        return False
    if is_type(el, "footnote"):
        return True
    return "footnote" in (el.get("class") or "").lower()


def is_noteref(el):
    if local(el) != "a":
        return False
    if is_type(el, "noteref"):
        return True
    parent = el.getparent()
    if parent is not None and local(parent) == "sup":
        for img in parent.iter(q(XHTML, "img")):
            if img.get("zy-footnote") or "epub-footnote" in (img.get("class") or ""):
                return True
    return False


def note_events(body):
    asides, refs = [], []
    for el in body.iter():
        if is_footnote_aside(el):
            asides.append(el)
        elif is_noteref(el):
            refs.append(el)
    return asides, refs


def preserve_tail_remove(el):
    parent = el.getparent()
    tail = el.tail
    prev = el.getprevious()
    if tail:
        if prev is not None:
            prev.tail = (prev.tail or "") + tail
        else:
            parent.text = (parent.text or "") + tail
    parent.remove(el)


# ---------------------------------------------------------------- inspect
def cmd_inspect(args):
    book = Path(args.book)
    if not book.exists():
        raise SystemExit(f"文件不存在: {book}")
    with zipfile.ZipFile(book) as z:
        names = z.namelist()
        info = {"file": str(book), "size": book.stat().st_size, "zip_entries": len(names)}
        root = Path(args.tmpdir) if args.tmpdir else work_dir(book, "inspect")
        if root.exists():
            shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True, exist_ok=True)
        z.extractall(root)
    try:
        raw_opf = find_opf(root)
        base = posixpath.dirname(raw_opf)
        opf_path = flatten_opf_dir(root, raw_opf)
        if base:
            names = [n[len(base) + 1:] if n.startswith(base + "/") else n for n in names]
        opf_tree = parse_opf(root, opf_path)
        opf_root = opf_tree.getroot()
        base = posixpath.dirname(opf_path)
        items = manifest(opf_root)
        spin = spine(items, opf_root)
        info["version"] = opf_root.get("version")
        info["opf"] = opf_path
        title = opf_root.find(f".//{q(DC, 'title')}")
        creator = opf_root.find(f".//{q(DC, 'creator')}")
        info["title"] = (title.text or "").strip() if title is not None else ""
        info["creator"] = (creator.text or "").strip() if creator is not None else ""
        info["language"] = lang_of(opf_root)
        props = [(it.get("properties") or "") for it in items.values()]
        info["nav"] = any("nav" in p.split() for p in props)
        info["ncx"] = any(it.get("media-type") == "application/x-dtbncx+xml" for it in items.values())
        info["cover_image"] = any("cover-image" in p.split() for p in props)
        info["modified"] = any((m.get("property") or "") == "dcterms:modified" for m in opf_root.findall(f".//{q(OPF, 'meta')}"))
        info["a11y"] = any((m.get("property") or "").startswith("schema:access") for m in opf_root.findall(f".//{q(OPF, 'meta')}"))

        # 注释
        refs_total = asides_total = noid = repeated = stale = notes_chapters = anchors = 0
        for item in spin:
            if item["media"] not in ("application/xhtml+xml", "text/html"):
                continue
            p = root / item["href"]
            if not p.exists():
                continue
            tree = parse_xhtml(p)
            body = tree.getroot().find(q(XHTML, "body"))
            if body is None:
                continue
            asides, refs = note_events(body)
            refs_total += len(refs)
            for el in body.iter():
                if (el.get("id") or "").startswith("note-"):
                    anchors += 1
            if not asides:
                continue
            notes_chapters += 1
            asides_total += len(asides)
            noid += sum(1 for a in asides if not a.get("id"))
            hrefs = [a.get("href", "").lstrip("#") for a in refs]
            repeated += len(hrefs) - len(set(hrefs))
            for aside, ref in zip(asides, refs):
                target_id = (ref.get("href") or "").lstrip("#")
                if aside.get("id") != target_id:
                    stale += 1
                else:
                    tgt = next((x for x in asides if x.get("id") == target_id), None)
                    if tgt is None or text_of(tgt) != text_of(aside):
                        stale += 1
        info["notes"] = {"refs": refs_total, "asides": asides_total, "endnote_anchors": anchors,
                         "asides_no_id": noid, "refs_repeated": repeated,
                         "stale_links": stale, "chapters": notes_chapters}

        # CSS
        css_text = ""
        for it in items.values():
            if it.get("media-type") == "text/css":
                p = root / posixpath.normpath(posixpath.join(base, it.get("href")))
                if p.exists():
                    css_text += p.read_text(encoding="utf-8", errors="replace")
        size_props = (r"(?:font-size|line-height|text-indent|letter-spacing|word-spacing|"
                      r"margin(?:-[a-z]+)?|padding(?:-[a-z]+)?|width|height)")
        info["css"] = {
            "px": len(re.findall(size_props + r"\s*:\s*[^;{}]*?\b\d+(?:\.\d+)?px\b", css_text, re.I)),
            "pt": len(re.findall(size_props + r"\s*:\s*[^;{}]*?\b\d+(?:\.\d+)?pt\b", css_text, re.I)),
            "font_face": len(re.findall(r"@font-face", css_text)),
            "text_indent": "text-indent" in css_text,
            "justify": len(re.findall(r"text-align\s*:\s*justify", css_text)),
            "page_rule": len(re.findall(r"@page", css_text)),
            "fixed_width": len(re.findall(r"width\s*:\s*\d+(?:\.\d+)?(?:px|pt)", css_text, re.I)),
        }

        # 图片
        imgs = [n for n in names if n.lower().endswith(IMAGE_EXT)]
        info["images"] = {"count": len(imgs)}
        if Image is not None:
            sizes = []
            for n in imgs:
                p = root / n
                try:
                    im = Image.open(p)
                    sizes.append((n, im.size, p.stat().st_size))
                except Exception:
                    pass
            info["images"]["largest"] = sorted(sizes, key=lambda x: -x[2])[:3]
            info["images"]["marker_like"] = sum(1 for _, (w, h), s in sizes if s < 20000 and w <= 120 and h <= 120)
            info["images"]["oversize"] = sum(1 for _, (w, h), _ in sizes if max(w, h) > 1920)
        # 文本完整性（Calibre 拍平的书常见：句子被切断、页脚注混进正文）
        term = "。！？…”’」』）】》!?；:"
        flat_note = re.compile(r"^(\d{1,2})\s*[［\[《（(A-Za-z\u4e00-\u9fff”‘“]")
        split_tail = short_frag = flat_notes = paras = 0
        for item in spin:
            if item["media"] not in ("application/xhtml+xml", "text/html"):
                continue
            p = root / item["href"]
            if not p.exists():
                continue
            body = parse_xhtml(p).getroot().find(q(XHTML, "body"))
            if body is None:
                continue
            if "endnotes.xhtml" in item["href"]:
                continue  # 书末注释不算正文
            for el in body.iter(q(XHTML, "p")):
                txt = re.sub(r"\s+", "", text_of(el))
                if not txt:
                    continue
                txt = re.sub(r"(\[\d+\]|\u21a9)+$", "", txt)
                if not txt:
                    continue
                paras += 1
                if el.find(f".//{q(XHTML, 'span')}[@class='calibre1']") is not None:
                    continue
                if txt[-1] not in term:
                    split_tail += 1
                if len(txt) < 14:
                    short_frag += 1
                m = flat_note.match(txt)
                if m and not re.fullmatch(r"\d{1,2}", txt):
                    if not (int(m.group(1)) >= 14 and len(txt) <= 13 and not re.search(r"[。，；：！？]", txt)):
                        flat_notes += 1
        info["text"] = {"paragraphs": paras, "split_tail": split_tail,
                        "short_frag": short_frag, "flat_notes": flat_notes}

        flags = []
        if (info["version"] or "").startswith("2"):
            flags.append("epub2")
        if info["notes"]["asides"] > 0:
            flags.append("notes.inline")
        if info["notes"]["asides_no_id"] > 0 or info["notes"]["stale_links"] > 0:
            flags.append("notes.stale-links")
        if (info["notes"]["refs"] and info["notes"]["endnote_anchors"]
                and info["notes"]["refs"] != info["notes"]["endnote_anchors"]):
            flags.append("notes.unpaired")
        if not info["nav"]:
            flags.append("nav.missing")
        if not info["ncx"]:
            flags.append("ncx.missing")
        if not info["cover_image"]:
            flags.append("cover.missing")
        if not info["modified"]:
            flags.append("modified.missing")
        if not info.get("a11y"):
            flags.append("a11y.missing")
        if info["css"]["px"] or info["css"]["pt"]:
            flags.append("css.fixed-units")
        if info["css"]["page_rule"]:
            flags.append("css.page-rule")
        if not info["css"]["text_indent"]:
            flags.append("css.no-indent")
        if info["images"].get("marker_like", 0) >= 3:
            flags.append("images.marker-tiny")
        if info["images"].get("oversize", 0):
            flags.append("images.oversize")
        split_ratio = info["text"]["split_tail"] / max(1, info["text"]["paragraphs"])
        info["text"]["split_ratio"] = round(split_ratio, 3)
        if split_ratio >= 0.12:
            flags.append("text.split")
        if info["text"]["flat_notes"] >= 10:
            flags.append("notes.flat")
        info["flags"] = flags
    finally:
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(f"文件: {info['file']}")
        print(f"版本: {info['version']}  标题: {info['title']}  语言: {info['language']}")
        n = info["notes"]
        print(f"注释: refs={n['refs']} asides={n['asides']} 书末锚点={n['endnote_anchors']} "
              f"无id={n['asides_no_id']} 重复引用={n['refs_repeated']} 错链疑点={n['stale_links']}")
        print(f"结构: nav={info['nav']} ncx={info['ncx']} cover-image={info['cover_image']} modified={info['modified']} a11y={info['a11y']}")
        c = info["css"]
        print(f"CSS: px={c['px']} pt={c['pt']} @page={c['page_rule']} indent={c['text_indent']} justify={c['justify']} @font-face={c['font_face']}")
        print(f"图片: {info['images'].get('count')} 张，疑似图标={info['images'].get('marker_like')}，超长边={info['images'].get('oversize')}")
        t = info["text"]
        print(f"文本: 段落={t['paragraphs']} 无句末标点={t['split_tail']}({t['split_ratio']:.1%}) "
              f"短残段={t['short_frag']} 疑似压平注释={t['flat_notes']}")
        print(f"体积: {info['size']} 字节，{info['zip_entries']} 个条目")
        print("风险标记: " + (", ".join(info["flags"]) if info["flags"] else "无"))
    return 0


# ---------------------------------------------------------------- fix
def build_nav_xhtml(entries, nav_dir, lang):
    lis = "\n".join(
        f'      <li><a href="{xml_escape(rel_href(href, nav_dir))}">{xml_escape(title)}</a></li>'
        for title, href in entries
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="{XHTML}" xmlns:epub="{EPUB}" xml:lang="{lang}" lang="{lang}">
<head><meta charset="utf-8"/><title>目录</title></head>
<body>
  <nav epub:type="toc" id="toc">
    <h1>目录</h1>
    <ol>
{lis}
    </ol>
  </nav>
</body>
</html>
"""


def build_endnotes(records, endnotes_dir, css_href, lang, title="注释"):
    groups = []
    current = None
    body = []
    for r in records:
        if r["group"] != current:
            current = r["group"]
            body.append(f'    <h2>{xml_escape(current)}</h2>')
        body.append(
            f'    <p class="endnote" id="{r["note_id"]}">'
            f'<a class="num" role="doc-backlink" href="{xml_escape(r["back_href"])}">[{r["no"]}]</a>'
            f'{xml_escape(r["text"])}'
            f'<a class="back" role="doc-backlink" href="{xml_escape(r["back_href"])}">↩</a></p>'
        )
    link = f'<link rel="stylesheet" type="text/css" href="{xml_escape(css_href)}"/>' if css_href else ""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="{XHTML}" xmlns:epub="{EPUB}" xml:lang="{lang}" lang="{lang}">
<head><meta charset="utf-8"/><title>{xml_escape(title)}</title>{link}</head>
<body class="calibre2">
  <section epub:type="endnotes" class="endnotes">
    <h1>{xml_escape(title)}</h1>
{chr(10).join(body)}
  </section>
</body>
</html>
"""


def prepare_chapter(tree, lang):
    root = tree.getroot()
    root.set(q(XML, "lang"), lang)
    root.set("lang", lang)
    head = root.find(q(XHTML, "head"))
    if head is not None:
        for meta in list(head.findall(q(XHTML, "meta"))):
            if meta.get("http-equiv"):
                head.remove(meta)
        if head.find(f'{q(XHTML, "meta")}[@charset]') is None:
            m = etree.Element(q(XHTML, "meta"))
            m.set("charset", "utf-8")
            head.insert(0, m)
        for link in list(head.findall(q(XHTML, "link"))):
            if (link.get("href") or "").endswith("page_styles.css"):
                head.remove(link)


def add_no_indent(tree):
    """针对 Calibre 转换书的常见 class 做缩进修正；不匹配则不动。"""
    body = tree.getroot().find(q(XHTML, "body"))
    if body is None:
        return
    for p in body.iter(q(XHTML, "p")):
        cls = p.get("class") or ""
        if "calibre7" not in cls:
            continue
        if p.find(f".//{q(XHTML, 'img')}") is not None:
            if "no-indent" not in cls:
                p.set("class", cls + " no-indent img-p")
            continue
        span = p.find(f".//{q(XHTML, 'span')}")
        if span is not None and (span.get("class") or "") in ("calibre13", "calibre14") and "no-indent" not in cls:
            p.set("class", cls + " no-indent")


def upgrade_opf(opf_tree, items, nav_href, endnotes_href, lang):
    pkg = opf_tree.getroot()
    pkg.set("version", "3.0")
    pkg.set(q(XML, "lang"), lang)
    md = pkg.find(q(OPF, "metadata"))
    if md is None:
        md = etree.SubElement(pkg, q(OPF, "metadata"))
    # 语言
    lang_el = md.find(q(DC, "language"))
    if lang_el is None:
        lang_el = etree.SubElement(md, q(DC, "language"))
    lang_el.text = lang
    # 清 OPF2 的 opf:role / opf:file-as，转成 EPUB3 refines
    refines = {(m.get("refines"), m.get("property")) for m in md.findall(q(OPF, "meta"))}
    for el in list(md):
        if local(el) not in ("creator", "contributor"):
            continue
        role = el.get(q(OPF, "role"))
        file_as = el.get(q(OPF, "file-as"))
        if local(el) == "creator":
            cid = el.get("id") or "creator"
            el.set("id", cid)
            if role and ("#" + cid, "role") not in refines:
                m = etree.SubElement(md, q(OPF, "meta"))
                m.set("refines", "#" + cid)
                m.set("property", "role")
                m.set("scheme", "marc:relators")
                m.text = role
            if file_as and ("#" + cid, "file-as") not in refines:
                m = etree.SubElement(md, q(OPF, "meta"))
                m.set("refines", "#" + cid)
                m.set("property", "file-as")
                m.text = file_as
        for k in list(el.attrib):
            if k.startswith("{" + OPF + "}"):
                del el.attrib[k]
    # OPF2 遗留属性/重复项：dc:date 的 opf:event 会触发 RSC-005
    for el in list(md):
        for k in list(el.attrib):
            if k.startswith("{" + OPF + "}"):
                del el.attrib[k]
    for tag in ("title", "date"):
        seen = False
        for el in list(md.findall(q(DC, tag))):
            if seen:
                md.remove(el)
            else:
                seen = True
    # identifier：去掉 OPF2 的 opf:scheme
    idents = md.findall(q(DC, "identifier"))
    for it in idents:
        it.attrib.pop(q(OPF, "scheme"), None)
    # modified
    if not any((m.get("property") or "") == "dcterms:modified" for m in md.findall(q(OPF, "meta"))):
        m = etree.SubElement(md, q(OPF, "meta"))
        m.set("property", "dcterms:modified")
        m.text = now_iso()
    # a11y
    for prop, val in (("schema:accessMode", "textual"),
                      ("schema:accessModeSufficient", "textual"),
                      ("schema:accessibilityFeature", "structuralNavigation"),
                      ("schema:accessibilityHazard", "none")):
        if not any((m.get("property") or "") == prop for m in md.findall(q(OPF, "meta"))):
            m = etree.SubElement(md, q(OPF, "meta"))
            m.set("property", prop)
            m.text = val
    # 封面语义：meta name=cover -> item properties
    cover_id = None
    for m in md.findall(q(OPF, "meta")):
        if m.get("name") == "cover":
            cover_id = m.get("content")
    if cover_id and cover_id in items:
        it = items[cover_id]
        if it.get("media-type", "").startswith("image/"):
            it.set("properties", "cover-image")
    for it in items.values():
        if it.get("id") == "cover" and (it.get("media-type") or "").startswith("image/"):
            it.set("properties", "cover-image")
    # nav / endnotes item
    mf = pkg.find(q(OPF, "manifest"))
    entries = [("nav", nav_href, "nav")]
    if endnotes_href:
        entries.append(("endnotes", endnotes_href, None))
    for item_id, href, props in entries:
        if not any(it.get("id") == item_id for it in mf.findall(q(OPF, "item"))):
            it = etree.SubElement(mf, q(OPF, "item"))
            it.set("id", item_id)
            it.set("href", href)
            it.set("media-type", "application/xhtml+xml")
            if props:
                it.set("properties", props)
    # 同一 href 重复声明会让 EPUBCheck 报 OPF-074：保留首项并合并属性
    seen = {}
    for it in list(mf.findall(q(OPF, "item"))):
        href = it.get("href") or ""
        keep = seen.get(href)
        if keep is None:
            seen[href] = it
            continue
        merged = set((keep.get("properties") or "").split()) | set((it.get("properties") or "").split())
        if merged:
            keep.set("properties", " ".join(sorted(merged)))
        sp0 = pkg.find(q(OPF, "spine"))
        if sp0 is not None:
            for r in sp0.findall(q(OPF, "itemref")):
                if r.get("idref") == it.get("id"):
                    r.set("idref", keep.get("id"))
        mf.remove(it)
    # spine 末尾加注释
    sp = pkg.find(q(OPF, "spine"))
    if endnotes_href and not any(r.get("idref") == "endnotes" for r in sp.findall(q(OPF, "itemref"))):
        r = etree.SubElement(sp, q(OPF, "itemref"))
        r.set("idref", "endnotes")
    return pkg


def write_ncx(build, opf_tree, items, ncx_href, extra_title, extra_href, ncx_entries):
    ncx_path = build / ncx_href
    if ncx_path.exists():
        tree = etree.parse(str(ncx_path))
        root = tree.getroot()
        for el in root.iter():
            el.attrib.pop("class", None)
        nav_map = root.find(q(NCX, "navMap"))
    else:
        root = etree.Element(q(NCX, "ncx"), nsmap={None: NCX})
        root.set("version", "2005-1")
        head = etree.SubElement(root, q(NCX, "head"))
        nav_map = etree.SubElement(root, q(NCX, "navMap"))
        tree = etree.ElementTree(root)
        for i, (title, href) in enumerate(ncx_entries or [], 1):
            np = etree.SubElement(nav_map, q(NCX, "navPoint"))
            np.set("id", f"nav-{i}")
            np.set("playOrder", str(i))
            label = etree.SubElement(np, q(NCX, "navLabel"))
            t = etree.SubElement(label, q(NCX, "text"))
            t.text = title
            c = etree.SubElement(np, q(NCX, "content"))
            c.set("src", rel_href(href, posixpath.dirname(ncx_href)))
    # uid 与 OPF 一致
    ident = opf_tree.getroot().find(f".//{q(DC, 'identifier')}")
    uid = (ident.text or "").strip() if ident is not None else ""
    for m in root.iter(q(NCX, "meta")):
        if m.get("name") == "dtb:uid":
            m.set("content", uid)
    play = 0
    for np in nav_map.findall(q(NCX, "navPoint")):
        try:
            play = max(play, int(np.get("playOrder") or 0))
        except ValueError:
            pass
    if extra_href:
        np = etree.SubElement(nav_map, q(NCX, "navPoint"))
        np.set("id", "nav-endnotes")
        np.set("playOrder", str(play + 1))
        label = etree.SubElement(np, q(NCX, "navLabel"))
        t = etree.SubElement(label, q(NCX, "text"))
        t.text = extra_title
        c = etree.SubElement(np, q(NCX, "content"))
        c.set("src", rel_href(extra_href, posixpath.dirname(ncx_href)))
    tree.write(str(ncx_path), encoding="utf-8", xml_declaration=True)


def prune_images(build, items, manifest_el, base):
    referenced = set()
    for it in list(items.values()):
        media = it.get("media-type") or ""
        href = it.get("href") or ""
        if not href:
            continue
        if media in ("application/xhtml+xml", "text/html"):
            p = build / href
            if p.exists():
                txt = p.read_text(encoding="utf-8", errors="replace")
                for m in re.findall(r'(?:src|href)\s*=\s*"([^"]+)"', txt):
                    if m.startswith(("http:", "https:", "mailto:", "data:", "#")):
                        continue
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(href), m.split("#")[0]))
                    referenced.add(target)
        elif media == "text/css":
            p = build / href
            if p.exists():
                txt = p.read_text(encoding="utf-8", errors="replace")
                for m in re.findall(r'url\(\s*[\'"]?([^\'")]+)', txt):
                    if m.startswith(("http:", "https:", "data:")):
                        continue
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(href), m.split("?")[0].split("#")[0]))
                    referenced.add(target)
    removed = 0
    for it in list(items.values()):
        if not (it.get("media-type") or "").startswith("image/"):
            continue
        href = it.get("href") or ""
        if href and href not in referenced:
            manifest_el.remove(it)
            p = build / href
            if p.exists():
                p.unlink()
            removed += 1
    return removed


def cmd_fix(args):
    src = Path(args.book)
    out = Path(args.out)
    if not src.exists():
        raise SystemExit(f"文件不存在: {src}")
    build = out.parent / (out.stem + ".build")
    if build.exists():
        shutil.rmtree(build, ignore_errors=True)
    extract_epub(src, build)
    opf_path = flatten_opf_dir(build, find_opf(build))
    opf_tree = parse_opf(build, opf_path)
    opf_root = opf_tree.getroot()
    base = posixpath.dirname(opf_path)
    items = manifest(opf_root)
    spin = spine(items, opf_root)
    lang = lang_of(opf_root)
    normalize_image_extensions(build, items)
    declare_svg_items(build, items)
    normalize_epub3(build, items)

    # 第一遍：找注释章节与注释文件位置
    note_items = []
    for item in spin:
        if item["media"] not in ("application/xhtml+xml", "text/html"):
            continue
        p = build / item["href"]
        if not p.exists():
            continue
        body = parse_xhtml(p).getroot().find(q(XHTML, "body"))
        if body is None:
            continue
        asides, refs = note_events(body)
        if asides:
            note_items.append((item, len(asides), len(refs)))
    if not note_items:
        if not args.css:
            raise SystemExit("未发现夹注；也没有提供 --css，无需处理")
        # 仅有 CSS 时仍升级结构
        note_items = []
    if note_items and any(a != b for _, a, b in note_items):
        detail = ", ".join(f"{Path(i['href']).name}:{a}/{b}" for i, a, b in note_items)
        raise SystemExit(f"注释块与引用数不一致，拒绝静默修改：{detail}（先人工检查）")

    has_notes = bool(note_items)
    first_note_href = note_items[0][0]["href"] if has_notes else None
    endnotes_href = posixpath.join(posixpath.dirname(first_note_href), "endnotes.xhtml") if has_notes else None
    nav_href = posixpath.join(base, "nav.xhtml")
    endnotes_dir = posixpath.dirname(endnotes_href) if endnotes_href else base

    # 主 CSS：优先选正文实际 <link> 引用的样式表（calibre 书的 page_styles.css 常无人引用）
    css_items = [it for it in items.values() if it.get("media-type") == "text/css"]
    linked = []
    for it in items.values():
        if it.get("media-type") not in ("application/xhtml+xml", "text/html"):
            continue
        hp = build / (it.get("href") or "")
        if not hp.exists():
            continue
        for m in re.findall(r'<link[^>]+href="([^"]+\.css)"', hp.read_text(encoding="utf-8", errors="replace")):
            linked.append(posixpath.normpath(posixpath.join(posixpath.dirname(it.get("href")), m)))
    order = []
    for h in linked:
        if h not in order:
            order.append(h)
    css_items.sort(key=lambda it: order.index(it.get("href")) if it.get("href") in order else len(order))
    css_href = css_items[0].get("href") if css_items else None
    css_rel_from_endnotes = rel_href(css_href, endnotes_dir) if css_href else ""

    # 第二遍：处理章节
    records = []
    note_no = 0
    last_h1 = ""
    for item in spin:
        href = item["href"]
        if item["media"] not in ("application/xhtml+xml", "text/html"):
            continue
        p = build / href
        if not p.exists():
            continue
        tree = parse_xhtml(p)
        body = tree.getroot().find(q(XHTML, "body"))
        if body is None:
            continue
        h1 = tree.getroot().find(f".//{q(XHTML, 'h1')}")
        h1t = text_of(h1) if h1 is not None else ""
        if h1t:
            last_h1 = h1t
        group = h1t or last_h1 or Path(href).stem
        asides, refs = note_events(body)
        if asides:
            chapter_dir = posixpath.dirname(href)
            for aside, ref in zip(asides, refs):
                note_no += 1
                note_text = clean("".join(aside.itertext()))
                if not note_text:
                    raise SystemExit(f"{Path(href).name}: 空注释")
                new_sup = etree.Element(q(XHTML, "sup"))
                new_sup.set("class", "note-ref")
                a = etree.SubElement(new_sup, q(XHTML, "a"))
                a.set(q(EPUB, "type"), "noteref")
                a.set("role", "doc-noteref")
                a.set("id", f"ref-{note_no}")
                a.set("href", f"{rel_href(endnotes_href, chapter_dir)}#note-{note_no}")
                a.text = f"[{note_no}]"
                sup = ref.getparent()
                while sup is not None and local(sup) != "sup":
                    sup = sup.getparent()
                if sup is not None:
                    new_sup.tail = sup.tail
                    sup.getparent().replace(sup, new_sup)
                else:
                    new_sup.tail = ref.tail
                    ref.getparent().replace(ref, new_sup)
                records.append({
                    "no": note_no, "group": group, "text": note_text,
                    "back_href": f"{rel_href(href, endnotes_dir)}#ref-{note_no}",
                    "note_id": f"note-{note_no}",
                })
            for aside in asides:
                preserve_tail_remove(aside)
        prepare_chapter(tree, lang)
        add_no_indent(tree)
        write_xhtml(tree, p)

    # 写注释页
    if has_notes:
        (build / endnotes_href).write_text(
            build_endnotes(records, endnotes_dir, css_rel_from_endnotes, lang),
            encoding="utf-8", newline="\n")

    # 目录条目：优先原 NCX
    ncx_item = next((it for it in items.values() if it.get("media-type") == "application/x-dtbncx+xml"), None)
    entries = []
    if ncx_item is not None:
        ncx_path = build / ncx_item.get("href")
        if ncx_path.exists():
            ncx_root = etree.parse(str(ncx_path)).getroot()
            nav_map = ncx_root.find(q(NCX, "navMap"))
            if nav_map is not None:
                for np in nav_map.findall(q(NCX, "navPoint")):
                    label = text_of(np.find(f"{q(NCX, 'navLabel')}/{q(NCX, 'text')}"))
                    c = np.find(q(NCX, "content"))
                    if c is None:
                        continue
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(ncx_item.get("href")), c.get("src").split("#")[0]))
                    entries.append((label, target))
    if not entries:
        for item in spin:
            if item["media"] in ("application/xhtml+xml", "text/html"):
                p = build / item["href"]
                if p.exists():
                    t = parse_xhtml(p).getroot().find(f".//{q(XHTML, 'title')}")
                    entries.append(((t.text or Path(item["href"]).stem) if t is not None else Path(item["href"]).stem, item["href"]))
    if has_notes:
        entries.append(("注释", endnotes_href))
    (build / nav_href).write_text(build_nav_xhtml(entries, posixpath.dirname(nav_href), lang), encoding="utf-8", newline="\n")

    # OPF / NCX
    upgrade_opf(opf_tree, items, nav_href, endnotes_href, lang)
    ncx_href = ncx_item.get("href") if ncx_item is not None else posixpath.join(base, "toc.ncx")
    if ncx_item is None:
        it = etree.SubElement(opf_root.find(q(OPF, "manifest")), q(OPF, "item"))
        it.set("id", "ncx")
        it.set("href", ncx_href)
        it.set("media-type", "application/x-dtbncx+xml")
        sp = opf_root.find(q(OPF, "spine"))
        sp.set("toc", "ncx")
    write_ncx(build, opf_tree, items, ncx_href, "注释", endnotes_href if has_notes else None, entries)
    # 写 OPF
    opf_tree.write(str(build / opf_path), encoding="utf-8", xml_declaration=True, pretty_print=True)

    # CSS 覆盖
    if args.css:
        css_text = Path(args.css).read_text(encoding="utf-8")
        # 追加到已有样式表，@charset/@namespace 只能出现在文件开头，必须去掉
        css_text = re.sub(r"@charset[^;]*;", "", css_text)
        css_text = re.sub(r"@namespace[^;]*;", "", css_text)
        if css_items:
            target = build / css_items[0].get("href")
            with open(target, "a", encoding="utf-8", newline="\n") as f:
                f.write("\n" + css_text + "\n")
        else:
            target = build / posixpath.join(base, "kindle.css")
            target.write_text(css_text, encoding="utf-8", newline="\n")
            mf = opf_root.find(q(OPF, "manifest"))
            it = etree.SubElement(mf, q(OPF, "item"))
            it.set("id", "kindle-css")
            it.set("href", posixpath.join(base, "kindle.css"))
            it.set("media-type", "text/css")
            opf_tree.write(str(build / opf_path), encoding="utf-8", xml_declaration=True, pretty_print=True)
    # 注释样式
    if has_notes:
        target = build / (css_items[0].get("href") if css_items else posixpath.join(base, "kindle.css"))
        with open(target, "a", encoding="utf-8", newline="\n") as f:
            f.write("\n" + NOTE_CSS + "\n")

    # 清理未引用图片
    removed_images = 0
    if not args.no_prune:
        removed_images = prune_images(build, items, opf_root.find(q(OPF, "manifest")), base)
        opf_tree.write(str(build / opf_path), encoding="utf-8", xml_declaration=True, pretty_print=True)

    if args.dry_run:
        print(f"[dry-run] 注释 {note_no} 条，章节 {len(note_items)} 个；将输出 {out}")
        shutil.rmtree(build, ignore_errors=True)
        return 0

    pack_epub(build, out)
    if not args.keep_build:
        shutil.rmtree(build, ignore_errors=True)
    info = {"out": str(out), "notes": note_no, "note_chapters": len(note_items),
            "removed_images": removed_images, "css": args.css or "", "size": out.stat().st_size}
    print(json.dumps(info, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- check
def cmd_check(args):
    book = Path(args.book)
    if not book.exists():
        raise SystemExit(f"文件不存在: {book}")
    errors, warnings = [], []
    with zipfile.ZipFile(book) as z:
        names = z.namelist()
        infos = z.infolist()
        if not infos or infos[0].filename != "mimetype" or infos[0].compress_type != zipfile.ZIP_STORED:
            errors.append("mimetype 不是第一项或不是 STORED")
        else:
            if z.read("mimetype") != b"application/epub+zip":
                errors.append("mimetype 内容错误")
        root = Path(args.tmpdir) if args.tmpdir else work_dir(book, "check")
        if root.exists():
            shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True, exist_ok=True)
        z.extractall(root)
    try:
        raw_opf = find_opf(root)
        base = posixpath.dirname(raw_opf)
        opf_path = flatten_opf_dir(root, raw_opf)
        if base:
            names = [n[len(base) + 1:] if n.startswith(base + "/") else n for n in names]
        opf_tree = parse_opf(root, opf_path)
        opf_root = opf_tree.getroot()
        items = manifest(opf_root)
        spin = spine(items, opf_root)
        listed = {(it.get("href") or "") for it in items.values()}
        unlisted = [n for n in names if n not in listed and n not in ("mimetype", opf_path)
                    and not n.startswith("META-INF/")]
        if unlisted:
            errors.append(f"有 {len(unlisted)} 个文件未列入 manifest: {unlisted[:3]}")
        for it in items.values():
            if it.get("href") not in names:
                errors.append(f"manifest 文件缺失: {it.get('href')}")
        for ref in spin:
            if ref["href"] not in names:
                errors.append(f"spine 文件缺失: {ref['href']}")
        # 收集 id
        xhtml_files = [it.get("href") for it in items.values() if it.get("media-type") in ("application/xhtml+xml", "text/html")]
        ids = {}
        for href in xhtml_files:
            p = root / href
            if not p.exists():
                continue
            tree = parse_xhtml(p)
            ids[href] = {el.get("id") for el in tree.getroot().iter() if el.get("id")}
        # 内部链接
        broken = []
        for href in xhtml_files:
            p = root / href
            if not p.exists():
                continue
            txt = p.read_text(encoding="utf-8", errors="replace")
            for m in re.finditer(r'(?:href|src)\s*=\s*"([^"]+)"', txt):
                target = m.group(1)
                if target.startswith(("http:", "https:", "mailto:", "data:", "kindle:", "text:")):
                    continue
                file_part, _, anchor = target.partition("#")
                if file_part:
                    full = posixpath.normpath(posixpath.join(posixpath.dirname(href), file_part))
                else:
                    full = href
                if full not in names and full not in ("",):
                    broken.append(f"{href} -> {target}")
                    continue
                if anchor and full in ids and anchor not in ids[full]:
                    broken.append(f"{href} -> {target} (锚点不存在)")
        if broken:
            errors.append(f"{len(broken)} 个内部链接失效: {broken[:3]}")
        # 注释闭环
        refs, notes, backlinks = {}, {}, 0
        for href in xhtml_files:
            p = root / href
            if not p.exists():
                continue
            tree = parse_xhtml(p)
            for el in tree.getroot().iter():
                if local(el) == "a":
                    if is_noteref(el):
                        refs[el.get("id")] = el.get("href")
                    if el.get("role") == "doc-backlink":
                        backlinks += 1
                if (el.get("id") or "").startswith("note-"):
                    notes[el.get("id")] = href
        if refs or notes:
            if len(refs) != len(notes):
                errors.append(f"注释数量不一致: refs={len(refs)} notes={len(notes)}")
            for ref_id, href in refs.items():
                if not href or "#note-" not in href:
                    errors.append(f"引用 {ref_id} 未指向 note-*")
            bad_back = 0
            for href in xhtml_files:
                p = root / href
                if not p.exists():
                    continue
                tree = parse_xhtml(p)
                for el in tree.getroot().iter():
                    if local(el) == "a" and el.get("role") == "doc-backlink":
                        t = el.get("href") or ""
                        anchor = t.partition("#")[2]
                        if anchor not in refs:
                            bad_back += 1
            if bad_back:
                errors.append(f"{bad_back} 个回链指向不存在的引用")
        # 正文对比
        if args.compare:
            cmp_root = Path(args.tmpdir) / (book.stem + ".cmp") if args.tmpdir else work_dir(Path(args.compare), "compare")
            if cmp_root.exists():
                shutil.rmtree(cmp_root, ignore_errors=True)
            cmp_root.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(args.compare) as z2:
                z2.extractall(cmp_root)
            try:
                o_opf = parse_opf(cmp_root, flatten_opf_dir(cmp_root, find_opf(cmp_root)))
                o_items = manifest(o_opf.getroot())

                def book_text(rootx, itemsx):
                    """全书正文总字数：按内容累加，不按文件名配对（新增/移动文件不算差异）。"""
                    tot = 0
                    for it in itemsx.values():
                        if it.get("media-type") not in ("application/xhtml+xml", "text/html"):
                            continue
                        pth = rootx / (it.get("href") or "")
                        if not pth.exists():
                            continue
                        bt = parse_xhtml(pth).getroot().find(q(XHTML, "body"))
                        if bt is None:
                            continue
                        for a in list(bt.iter()):
                            if local(a) == "aside" or is_type(a, "endnotes") \
                                    or "endnotes" in (a.get("class") or "").split():
                                preserve_tail_remove(a)
                        tot += len(re.sub(r"\s+", "", "".join(bt.itertext())))
                    return tot

                o_total = book_text(cmp_root, o_items)
                n_total = book_text(root, items)
                diff = n_total - o_total
                ratio = abs(diff) / max(1, o_total)
                line = f"正文对比: 原={o_total} 新={n_total} 差={diff:+d} ({ratio:.2%})"
                print(line)
                if ratio > args.max_diff:
                    errors.append(f"正文差异超过 {args.max_diff:.0%}: {line}")
            finally:
                shutil.rmtree(cmp_root, ignore_errors=True)
        # EPUBCheck
        if args.epubcheck:
            rc = run_epubcheck(book, args.jar)
            if rc != 0:
                errors.append(f"EPUBCheck 未通过（exit={rc}）")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print(f"结论: {'PASS' if not errors else 'FAIL'}")
    for e in errors:
        print("  ERROR:", e)
    for w in warnings:
        print("  WARN:", w)
    return 0 if not errors else 1


# ---------------------------------------------------------------- epubcheck
def find_epubcheck_jar(explicit=None):
    if explicit:
        p = Path(explicit)
        if p.exists():
            return p
    env = os.environ.get("EPUBCHECK_JAR")
    if env and Path(env).exists():
        return Path(env)
    here = Path(__file__).resolve()
    for base in (here.parent.parent / "tools" / "epubcheck", Path.home() / ".agents" / "skills" / "epub-kindle" / "tools" / "epubcheck"):
        jar = base / "epubcheck.jar"
        if jar.exists():
            return jar
    # 本机已有的 EPUBCheck：先找现成的，别急着下载
    cwd = Path.cwd()
    patterns = (
        "epubcheck.jar",
        "tools/epubcheck/epubcheck.jar",
        "*epubcheck*/epubcheck.jar",
        "*/*epubcheck*/epubcheck.jar",
        "*/*/*epubcheck*/epubcheck.jar",
        "_ebook_research/tools/*/epubcheck/epubcheck.jar",
        "*/tools/epubcheck/epubcheck.jar",
    )
    for pat in patterns:
        try:
            for jar in sorted(cwd.glob(pat)):
                if jar.is_file():
                    return jar
        except Exception:
            pass
    return None


def install_epubcheck():
    here = Path(__file__).resolve()
    tools = here.parent.parent / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    tmp = tools / "_dl"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    cmd = [sys.executable, "-m", "pip", "download", "epubcheck", "-d", str(tmp), "--no-deps"]
    print("下载 EPUBCheck:", " ".join(cmd))
    r = subprocess.run(cmd)
    if r.returncode != 0:
        return None
    whl = next(tmp.glob("*.whl"), None)
    if whl is None:
        return None
    with zipfile.ZipFile(whl) as z:
        z.extractall(tmp)
    pkg = tmp / "epubcheck"
    if not (pkg / "epubcheck.jar").exists():
        for p in tmp.rglob("epubcheck.jar"):
            pkg = p.parent
            break
    dest = tools / "epubcheck"
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(pkg, dest)
    shutil.rmtree(tmp, ignore_errors=True)
    return dest / "epubcheck.jar"


def run_epubcheck(book, jar_arg=None):
    jar = Path(jar_arg) if jar_arg else find_epubcheck_jar()
    if jar is None or not jar.exists():
        print("未找到 EPUBCheck。先运行: python epub_kindle.py epubcheck BOOK --install")
        return 3
    cmd = ["java", "-jar", str(jar), str(book)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (r.stdout or "") + (r.stderr or "")
    lines = [l for l in out.splitlines() if l.strip()]
    print("\n".join(lines[-25:]))
    return r.returncode


def cmd_epubcheck(args):
    if args.install:
        jar = install_epubcheck()
        if jar is None:
            print("安装失败：需要可用的 pip 与网络（建议国内镜像）")
            return 3
        print("EPUBCheck 安装到:", jar)
    jar = find_epubcheck_jar(args.jar)
    if jar is None:
        print("未找到 EPUBCheck；加 --install 自动安装")
        return 3
    rc = run_epubcheck(Path(args.book), str(jar))
    return rc


# ---------------------------------------------------------------- kindle
def find_calibre():
    """按环境变量 → PATH → 平台默认位置查找 ebook-convert。"""
    for env in ("EBOOK_CONVERT", "CALIBRE_EBOOK_CONVERT"):
        val = os.environ.get(env)
        if val and Path(val).exists():
            return val
    exe = shutil.which("ebook-convert")
    if exe:
        return exe
    for cand in ("/Applications/calibre.app/Contents/MacOS/ebook-convert",
                 r"C:\Program Files\Calibre2\ebook-convert.exe",
                 r"C:\Program Files (x86)\Calibre2\ebook-convert.exe"):
        if Path(cand).exists():
            return cand
    return None


def cmd_kindle(args):
    exe = find_calibre()
    if not exe:
        print("未找到 ebook-convert：安装 Calibre，或设 EBOOK_CONVERT 指向可执行文件")
        return 3
    src = Path(args.book)
    out = Path(args.output) if args.output else src.with_suffix(".azw3")
    cmd = [exe, str(src), str(out), "--output-profile", args.profile, "--disable-font-rescaling"]
    if args.dry_run:
        print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
        return 0
    if out.exists():
        out.unlink()
    print("转换:", out.name)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = ((r.stdout or "") + (r.stderr or "")).splitlines()[-8:]
    print("\n".join(tail))
    if r.returncode != 0 or not out.exists():
        print("失败提示：受限沙箱下 Calibre 可能因临时目录被拒（WinError 5）；放宽权限或在本机终端重试。")
        return r.returncode or 1
    print(f"OK: {out}  {out.stat().st_size} bytes")
    return 0


# ---------------------------------------------------------------- tidy
TIDY_TERM = "。！？…”’」』）】》!?"
TIDY_HAN = re.compile(r"[\u4e00-\u9fff]")
TIDY_NEAR = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef"
TIDY_HEAD = re.compile(r"^(\d{2})[^\d]{1,12}$")


def _in(ch, chars):
    return len(ch) == 1 and re.match("[" + chars + "]", ch) is not None


def _text_nodes(el):
    """按文档顺序列出元素内的文字节点，写成 (owner, attr) 方便回填。"""
    nodes = []

    def walk(e):
        if e.text:
            nodes.append([e, "text"])
        for ch in e:
            walk(ch)
            if ch.tail:
                nodes.append([ch, "tail"])

    walk(el)
    return nodes


def tidy_polish(body, stats):
    """删 CJK 间多余空格、半角标点转全角、ASCII 引号转中文引号。"""
    for el in list(body.iter(q(XHTML, "p"))) + list(body.iter(q(XHTML, "li"))):
        nodes = _text_nodes(el)
        if not nodes:
            continue
        chars = []          # [(node_index, char)]
        for ni, (owner, attr) in enumerate(nodes):
            for ch in getattr(owner, attr) or "":
                chars.append((ni, ch))
        if not chars:
            continue
        alt = False
        for i, (ni, ch) in enumerate(chars):
            prev = chars[i - 1][1] if i else ""
            nxt = chars[i + 1][1] if i + 1 < len(chars) else ""
            if ch == '"':
                if _in(prev, "\uff1a\uff0c\u201c\u2018\uff08\u3010\u2014\u2026") or prev == "":
                    chars[i] = (ni, "\u201c")
                elif nxt == "" or _in(nxt, "\u3002\uff0c\u3001\uff1b\uff1a\uff01\uff1f\uff09\u300b\u3011\u2026.,;:?!"):
                    chars[i] = (ni, "\u201d")
                elif _in(prev, TIDY_NEAR) and _in(nxt, TIDY_NEAR):
                    chars[i] = (ni, "\u201c" if not alt else "\u201d")
                    alt = not alt
                else:
                    chars[i] = (ni, "\u201d")
                stats["quote"] += 1
                continue
            if ch == "'":
                if _in(prev, "A-Za-z") and _in(nxt, "A-Za-z"):
                    continue
                if _in(prev, "\uff1a\uff0c\u201c\u2018\uff08\u3010\u2014\u2026") or prev == "":
                    chars[i] = (ni, "\u2018")
                elif nxt == "" or _in(nxt, "\u3002\uff0c\u3001\uff1b\uff1a\uff01\uff1f\uff09\u300b\u3011\u2026.,;:?!"):
                    chars[i] = (ni, "\u2019")
                elif _in(prev, TIDY_NEAR) and _in(nxt, TIDY_NEAR):
                    chars[i] = (ni, "\u2018" if not alt else "\u2019")
                    alt = not alt
                else:
                    chars[i] = (ni, "\u2019")
                stats["quote"] += 1
                continue
            rep = {",": "\uff0c", ";": "\uff1b", ":": "\uff1a", "?": "\uff1f", "!": "\uff01"}.get(ch)
            if rep and (_in(prev, TIDY_NEAR) or _in(nxt, TIDY_NEAR)):
                chars[i] = (ni, rep)
                stats["punct"] += 1
                continue
            if ch == "." and _in(prev, TIDY_NEAR) and _in(nxt, TIDY_NEAR):
                chars[i] = (ni, "\u3002")
                stats["punct"] += 1
        # 第二遍：两边都是汉字/中文标点的空格删掉
        kept = []
        for i, (ni, ch) in enumerate(chars):
            if ch in " \t":
                prev = kept[-1][1] if kept else ""
                nxt = chars[i + 1][1] if i + 1 < len(chars) else ""
                if _in(prev, TIDY_NEAR) and _in(nxt, TIDY_NEAR):
                    stats["space"] += 1
                    continue
            kept.append((ni, ch))
        for ni, (owner, attr) in enumerate(nodes):
            setattr(owner, attr, "".join(ch for k, ch in kept if k == ni))


def _plain(el):
    return text_of(el).strip()


def _is_heading(el):
    return el.find(f".//{q(XHTML, 'span')}[@class='calibre1']") is not None


def tidy_join(body, stats):
    """合并被段落切断的句子。"""
    comma = "\uff0c\u3001\uff1b"
    while True:
        kids = list(body)
        did = False
        for i, a in enumerate(kids):
            if local(a) != "p" or _is_heading(a) or a.find(f".//{q(XHTML, 'span')}[@class='calibre1']") is not None:
                continue
            j = i + 1
            spacers = []
            while j < len(kids) and local(kids[j]) == "div" and re.fullmatch(r"[\s\xa0]*", "".join(kids[j].itertext())):
                spacers.append(kids[j])
                j += 1
            if j >= len(kids) or local(kids[j]) != "p":
                continue
            b = kids[j]
            if _note_number(a) is not None or _note_number(b) is not None:
                continue  # 别把正文并进注释，或把两条注释并成一条
            ta, tb = _plain(a), _plain(b)
            if not ta or not tb:
                continue
            ta_cmp = re.sub(r"(\s*\[\d+\])+\s*$", "", ta)
            if not ta_cmp or ta_cmp.endswith("\u2026") or tb.startswith(("\u201c", "\u2018")):
                continue
            if tb.rstrip().endswith(("--", "-")) or (len(tb) < 20 and tb[-1] in ",; "):
                continue
            last = ta_cmp[-1]
            ok = last in comma or last == "\u2014"
            if not ok and TIDY_HAN.match(last) and (TIDY_HAN.match(tb[:1]) or tb[:1] in "\u201c"):
                ok = True
            if not ok and TIDY_HAN.match(last) and re.match(r"^(\u2014\u2014|--)", tb):
                ok = True
            if not ok:
                continue
            # b 的文字要接在 a 现有内容的末尾，再接 b 的子元素
            if b.text:
                if len(a):
                    a[-1].tail = (a[-1].tail or "") + b.text
                else:
                    a.text = (a.text or "") + b.text
            for child in list(b):
                b.remove(child)
                a.append(child)
            b.getparent().remove(b)
            for sp in spacers:
                sp.getparent().remove(sp)
            stats["join"] += 1
            did = True
            break
        if not did:
            return


def cmd_tidy(args):
    book = Path(args.book)
    if not book.exists():
        raise SystemExit(f"文件不存在: {book}")
    build = Path(args.out).parent / (Path(args.out).stem + ".build") if args.out else work_dir(book, "tidy")
    if build.exists():
        shutil.rmtree(build, ignore_errors=True)
    build.mkdir(parents=True)
    extract_epub(book, build)
    opf_path = flatten_opf_dir(build, find_opf(build))
    opf_tree = parse_opf(build, opf_path)
    opf_root = opf_tree.getroot()
    base = posixpath.dirname(opf_path)
    items = manifest(opf_root)
    spin = spine(items, opf_root)
    stats = {"space": 0, "punct": 0, "quote": 0, "join": 0, "heading": 0}
    promoted = []
    for item in spin:
        if item["media"] not in ("application/xhtml+xml", "text/html"):
            continue
        path = build / item["href"]
        if not path.exists():
            continue
        txt = path.read_text(encoding="utf-8", errors="replace")
        toc_page = "calibre_generated_inline_toc" in txt
        endnotes_page = 'class="endnote"' in txt
        tree = parse_xhtml(path)
        body = tree.getroot().find(q(XHTML, "body"))
        if body is None:
            continue
        for el in body.iter():
            if local(el) in ("h1", "h2", "h3", "p") and text_of(el).strip() == "Table of Contents":
                el.text = "\u76ee\u5f55"
                for ch in list(el):
                    el.remove(ch)
        for el in tree.getroot().iter(q(XHTML, "title")):
            if text_of(el).strip() == "Table of Contents":
                el.text = "\u76ee\u5f55"
        if not args.no_headings and not toc_page:
            for p in body.findall(q(XHTML, "p")):
                t = _plain(p)
                m = TIDY_HEAD.match(t)
                if not m or re.search(r"[\u3002\uff0c\uff1b\uff1a\uff01\uff1f]", t):
                    continue
                if p.get("id") is not None or _is_heading(p):
                    continue
                num = int(m.group(1))
                if num < 2:
                    continue
                h2 = etree.Element(q(XHTML, "h2"))
                h2.set("class", "section-title")
                h2.set("id", f"sec{num}")
                h2.text = t
                p.addprevious(h2)
                p.getparent().remove(p)
                promoted.append((item["href"], num, t))
                stats["heading"] += 1
        if not args.no_polish:
            tidy_polish(body, stats)
        if not args.no_join and not toc_page and not endnotes_page:
            tidy_join(body, stats)
        write_xhtml(tree, path)
    if promoted:
        _add_nav_entries(build, opf_tree, promoted)
    if args.dry_run:
        print(json.dumps(stats, ensure_ascii=False))
        shutil.rmtree(build, ignore_errors=True)
        return 0
    out = Path(args.out) if args.out else book
    pack_epub(build, out)
    shutil.rmtree(build, ignore_errors=True)
    print(json.dumps({"out": str(out), **stats}, ensure_ascii=False))
    return 0


def _add_nav_entries(build, opf_tree, promoted):
    """把 promoted 的标题写入 nav.xhtml 与 toc.ncx。"""
    opf_root = opf_tree.getroot()
    items = manifest(opf_root)
    nav_href = next((it.get("href") for it in items.values() if "nav" in (it.get("properties") or "").split()), None)
    if nav_href:
        nav_path = build / nav_href
        if nav_path.exists():
            nd = parse_xhtml(nav_path)
            ol = nd.getroot().find(f".//{q(XHTML, 'ol')}")
            if ol is not None:
                for href, num, title in sorted(promoted, key=lambda x: x[1]):
                    li = etree.Element(q(XHTML, "li"))
                    a = etree.SubElement(li, q(XHTML, "a"))
                    a.set("href", rel_href(f"{href}#sec{num}", posixpath.dirname(nav_href)))
                    a.text = title
                    pos = None
                    for idx, node in enumerate(ol.findall(q(XHTML, "li"))):
                        label = re.sub(r"\s+", "", text_of(node))
                        if re.match(r"^\d{2}", label) and int(label[:2]) > num:
                            pos = idx
                            break
                    ol.append(li) if pos is None else ol.insert(pos, li)
                write_xhtml(nd, nav_path)
    ncx_href = next((it.get("href") for it in items.values() if it.get("media-type") == "application/x-dtbncx+xml"), None)
    if not ncx_href:
        return
    ncx_path = build / ncx_href
    if not ncx_path.exists():
        return
    nd = parse_xhtml(ncx_path)
    nav_map = nd.getroot().find(q(NCX, "navMap"))
    if nav_map is None:
        return
    play = max([int(np.get("playOrder") or 0) for np in nav_map.findall(q(NCX, "navPoint"))] or [0])
    for href, num, title in sorted(promoted, key=lambda x: x[1]):
        play += 1
        np = etree.Element(q(NCX, "navPoint"))
        np.set("id", f"nav-sec{num}")
        np.set("playOrder", str(play))
        label = etree.SubElement(np, q(NCX, "navLabel"))
        etree.SubElement(label, q(NCX, "text")).text = title
        etree.SubElement(np, q(NCX, "content")).set(
            "src", rel_href(f"{href}#sec{num}", posixpath.dirname(ncx_href)))
        pos = None
        for idx, node in enumerate(nav_map.findall(q(NCX, "navPoint"))):
            label_txt = re.sub(r"\s+", "", text_of(node))
            if re.match(r"^\d{2}", label_txt) and int(label_txt[:2]) > num:
                pos = idx
                break
        nav_map.append(np) if pos is None else nav_map.insert(pos, np)
    write_xhtml(nd, ncx_path)


# ---------------------------------------------------------------- notes
NOTE_START = re.compile(r"^(\d{1,2})\s*")
NOTE_TERM = "\u3002\uff01\uff1f\u2026\u201d"


def _note_number(el):
    """返回注释编号；不是注释返回 None。"""
    txt = _plain(el)
    if len(txt) < 4:
        return None
    if el.find(f".//{q(XHTML, 'span')}[@class='calibre1']") is not None:
        return None
    if re.match(r"^\d{4}", txt):
        return None
    m = NOTE_START.match(txt)
    if not m:
        return None
    num = int(m.group(1))
    rest = txt[len(m.group(0)):]
    if num >= 14 and len(rest) <= 12 and not re.search(r"[\u3002\uff0c\uff1b\uff1a\uff01\uff1f]", rest):
        return None
    return num


def cmd_notes(args):
    book = Path(args.book)
    if not book.exists():
        raise SystemExit(f"文件不存在: {book}")
    build = Path(args.out).parent / (Path(args.out).stem + ".build") if args.out else work_dir(book, "notes")
    if build.exists():
        shutil.rmtree(build, ignore_errors=True)
    build.mkdir(parents=True)
    extract_epub(book, build)
    opf_path = flatten_opf_dir(build, find_opf(build))
    opf_tree = parse_opf(build, opf_path)
    opf_root = opf_tree.getroot()
    base = posixpath.dirname(opf_path)
    man = opf_root.find(q(OPF, "manifest"))
    items = manifest(opf_root)
    spin = spine(items, opf_root)
    groups = []
    moved = 0
    split_total = anchored_total = 0
    for item in spin:
        if item["media"] not in ("application/xhtml+xml", "text/html"):
            continue
        href = item["href"]
        path = build / href
        if not path.exists():
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        if "calibre_generated_inline_toc" in raw or "endnotes.xhtml" in href:
            continue
        tree = parse_xhtml(path)
        body = tree.getroot().find(q(XHTML, "body"))
        if body is None:
            continue
        cid = Path(href).stem
        title_el = body.find(f".//{q(XHTML, 'span')}[@class='calibre1']")
        title = text_of(title_el).strip() if title_el is not None else cid
        # 合并只有编号的段落
        for el in list(body.iter(q(XHTML, "p"))):
            if etree.QName(el).localname != "p":
                continue
            if not re.fullmatch(r"\s*\d{1,2}\s*", _plain(el)):
                continue
            nxt = el.getnext()
            if nxt is not None and etree.QName(nxt).localname == "p":
                nxt.text = _plain(el) + (nxt.text or "")
                el.getparent().remove(el)
        els = [el for el in body.iter() if etree.QName(el).localname in ("p", "li")]
        # 注释与正文粘连时切开：只取注释部分，剩余文字留在正文
        glue = re.compile(r"^(\d{1,2}\s*［[：:]?粤方言[Jj]?］[^。]{1,16}。)\s*(.+)$", re.S)
        split = 0
        for el in list(body.iter(q(XHTML, "p"))):
            if not el.text:
                continue
            m = glue.match(el.text.strip())
            if not m or len(m.group(2).strip()) < 4:
                continue
            el.text = m.group(1).strip()
            p2 = etree.Element(q(XHTML, "p"))
            p2.set("class", el.get("class") or "calibre_3")
            p2.text = m.group(2).strip()
            for ch in list(el):
                el.remove(ch)
                p2.append(ch)
            for sup in list(p2.iter(q(XHTML, "sup"))):
                sup.getparent().remove(sup)
            el.addnext(p2)
            split += 1
        els = [el for el in body.iter() if etree.QName(el).localname in ("p", "li")]
        selected = []
        for el in els:
            if etree.QName(el).localname == "li" and el.find(f".//{q(XHTML, 'p')}") is not None:
                continue
            if _note_number(el) is not None:
                selected.append(el)
        if not selected:
            continue
        # 引用点优先级：原书 <sup> > 同页行内编号 > 注释术语 > 段末
        REF_DIGIT = re.compile(r"(?<=[\u4e00-\u9fff”’。，、；：！？》」])\s?([0-9IlZz])(?=[\u4e00-\u9fff。，、；：！？…”’,.;:!?）(（\[\s—]|$)")
        DIGIT_VALUE = {"1": 1, "I": 1, "l": 1, "2": 2, "z": 2, "Z": 2}
        order = list(body.iter())
        pos_of = {id(x): i for i, x in enumerate(order)}
        sel_ids = {id(x) for x in selected}
        anchors = {}
        for i, el in enumerate(order):
            if local(el) != "sup":
                continue
            anc = el.getparent()
            inside = False
            while anc is not None:
                if id(anc) in sel_ids:
                    inside = True
                    break
                anc = anc.getparent()
            if inside:
                continue
            nxt = next((n for n in selected if pos_of[id(n)] > i and id(n) not in anchors), None)
            if nxt is not None:
                anchors[id(nxt)] = el

        # 页组窗口：同一页的注释共用一段正文，窗口 = 上页末注释之后的正文
        # 正文候选段落：排除注释自身及其容器（li/ul），否则会锚到注释文字上
        skip_ids = set()
        for el in selected:
            a2 = el.getparent()
            while a2 is not None and local(a2) != "body":
                skip_ids.add(id(a2))
                a2 = a2.getparent()
        body_seq = list(els)
        cand_list = [(i, el) for i, el in enumerate(body_seq)
                     if local(el) == "p" and id(el) not in sel_ids and id(el) not in skip_ids]
        idx_of = {id(x): i for i, x in enumerate(body_seq)}
        notes_seq = [(idx_of[id(el)], _note_number(el), el) for el in selected]
        page_groups = []
        for kk, (i, n, el) in enumerate(notes_seq):
            if kk == 0 or n == 1 or n != notes_seq[kk - 1][1] + 1:
                page_groups.append([])
            page_groups[-1].append((i, n, el))
        loc = {}
        prev_last = -1
        for g in page_groups:
            lo, hi = prev_last + 1, g[0][0] - 1
            for i, n, el in g:
                hit = None
                for j, pel in reversed(cand_list):
                    if not (lo <= j <= hi):
                        continue
                    txt = _plain(pel)
                    for m in REF_DIGIT.finditer(txt):
                        if DIGIT_VALUE.get(m.group(1)) == n:
                            hit = (pel, m.start(1), True)
                            break
                    if hit:
                        break
                if hit is None:
                    note_txt = _plain(el)
                    terms = [w for w in re.findall(r"[“\"]([^“”\"]{2,8})[”\"]", note_txt)
                             if re.fullmatch(r"[\u4e00-\u9fff]{2,}", w)]
                    win = [(pel, _plain(pel)) for j, pel in cand_list if lo <= j <= hi]
                    for j in range(len(win) - 1, -1, -1):
                        pel, txt = win[j]
                        best = -1
                        for w in terms:
                            q2 = txt.rfind(w)
                            if q2 >= 0 and q2 + len(w) > best:
                                best = q2 + len(w)
                        if best >= 0:
                            hit = (pel, best, False)
                            break
                if hit is None:
                    # 注释里的 3~6 字中文片段，在全页窗口内只出现一次的，用来定位
                    runs = re.findall(r"[\u4e00-\u9fff]{3,}", note_txt)
                    cands = []
                    for run in runs:
                        for L in range(min(6, len(run)), 2, -1):
                            cands.extend(run[i:i + L] for i in range(0, len(run) - L + 1))
                    seen = set()
                    cands = [c for c in cands if not (c in seen or seen.add(c))]
                    counts = {}
                    for _, txt in win:
                        for c in cands:
                            if c in txt:
                                counts[c] = counts.get(c, 0) + txt.count(c)
                    uniq = [c for c in cands if counts.get(c) == 1]
                    uniq.sort(key=len, reverse=True)
                    for c in uniq[:20]:
                        for pel, txt in reversed(win):
                            q2 = txt.rfind(c)
                            if q2 >= 0:
                                hit = (pel, q2 + len(c), False)
                                break
                        if hit:
                            break
                if hit:
                    loc[id(el)] = hit
            prev_last = g[-1][0]

        seq = {}
        stats2 = {'digit': 0, 'term': 0, 'fallback': 0}
        pending = []      # (pel, offset, remove_char, sup)
        fallback = []     # (prev_el, sup) 或 (el, sup)
        for k, el in enumerate(selected, 1):
            inner = (el.text or "") + "".join(etree.tostring(c, encoding="unicode") for c in el)
            inner = NOTE_START.sub("", inner.strip(), count=1).strip()
            note_id, ref_id = f"note-{cid}-{k}", f"ref-{cid}-{k}"
            tmp = etree.fromstring(f'<p xmlns="{XHTML}">{inner}</p>'.encode("utf-8"),
                                   parser=etree.XMLParser(recover=True))
            for a2 in list(tmp.iter(q(XHTML, "a"))):
                _unwrap(a2)
            inner = (tmp.text or "") + "".join(etree.tostring(c, encoding="unicode") for c in tmp)

            sup = etree.Element(q(XHTML, "sup"))
            sup.set("class", "note-ref")
            link = etree.SubElement(sup, q(XHTML, "a"))
            link.set("id", ref_id)
            link.set("href", f"endnotes.xhtml#{note_id}")
            link.set(q(EPUB, "type"), "noteref")
            link.set("role", "doc-noteref")
            link.text = f"[{k}]"

            anchor = anchors.get(id(el))
            anchor_raw = anchor
            if anchor is not None:
                anc = anchor.getparent()
                while anc is not None:
                    cls = anc.get("class") or ""
                    if local(anc) == "span" and ("calibre1" in cls or "bold" in cls):
                        anchor = None  # 落在章题里：改挂段末
                        break
                    if local(anc) in ("p", "body"):
                        break
                    anc = anc.getparent()
            target = loc.get(id(el))
            if anchor is not None:
                sup.tail = anchor.tail
                anchor.addprevious(sup)
                anchor.getparent().remove(anchor)
            elif target is not None:
                if anchor_raw is not None:
                    anchor_raw.getparent().remove(anchor_raw)
                pending.append((target[0], target[1], target[2], sup))
                stats2['digit' if target[2] else 'term'] += 1
            else:
                if anchor_raw is not None:
                    anchor_raw.getparent().remove(anchor_raw)
                prev = None
                pos = els.index(el)
                for cand in reversed(els[:pos]):
                    if cand in selected:
                        continue
                    if etree.QName(cand).localname in ("p", "h1", "h2", "h3", "div"):
                        prev = cand
                        break
                if prev is None:
                    prev = etree.Element(q(XHTML, "p"))
                    prev.set("class", "calibre_3")
                    el.addprevious(prev)
                fallback.append((prev, sup))
                stats2['fallback'] += 1
            seq[k] = (k, inner, note_id, ref_id)

        # 先插段内锚点（从后往前，避免偏移漂移），再补段末标记
        for pel, off, cut, sup in sorted(pending, key=lambda x: -x[1]):
            _insert_marker(pel, off, sup, cut)
        for prev, sup in fallback:
            prev.append(sup)

        seq = [seq[k] for k in sorted(seq)]
        for el in selected:
            parent = el.getparent()
            parent.remove(el)
            if local(parent) == "li" and len(parent) == 0:
                gp = parent.getparent()
                gp.remove(parent)
                if local(gp) == "ul" and len(gp) == 0:
                    gp.getparent().remove(gp)
            elif local(parent) == "ul" and len(parent) == 0:
                parent.getparent().remove(parent)
            moved += 1
        groups.append((href, title, seq))
        anchored_total += len(anchors) + stats2['digit'] + stats2['term']
        split_total += split
        write_xhtml(tree, path)
    if not moved:
        print(json.dumps({"moved": 0}, ensure_ascii=False))
        shutil.rmtree(build, ignore_errors=True)
        return 0
    endnote_dir = posixpath.dirname(groups[0][0]) if groups else base
    endnotes_href = posixpath.join(endnote_dir, "endnotes.xhtml")
    css_items = [it for it in items.values() if it.get("media-type") == "text/css"]
    if args.css and css_items:
        css_path = build / css_items[0].get("href")
        css_text = re.sub(r"@charset[^;]*;", "", Path(args.css).read_text(encoding="utf-8"))
        with open(css_path, "a", encoding="utf-8", newline="\n") as f:
            f.write("\n" + css_text + "\n")
    css_rel = rel_href(css_items[0].get("href"), endnote_dir) if css_items else None
    _write_endnotes(build, endnotes_href, groups, css_rel)
    if args.dry_run:
        print(json.dumps({"moved": moved, "chapters": len(groups),
                          "anchored": anchored_total, "split": split_total}, ensure_ascii=False))
        shutil.rmtree(build, ignore_errors=True)
        return 0
    # manifest + spine
    it = etree.SubElement(man, q(OPF, "item"))
    it.set("id", "endnotes")
    it.set("href", endnotes_href)
    it.set("media-type", "application/xhtml+xml")
    sp = opf_root.find(q(OPF, "spine"))
    ref = etree.SubElement(sp, q(OPF, "itemref"))
    ref.set("idref", "endnotes")
    opf_tree.write(str(build / opf_path), encoding="utf-8", xml_declaration=True, pretty_print=True)
    _append_nav_link(build, opf_tree, endnotes_href, args.title)
    out = Path(args.out) if args.out else book
    pack_epub(build, out)
    shutil.rmtree(build, ignore_errors=True)
    print(json.dumps({"out": str(out), "moved": moved, "chapters": len(groups),
                      "anchored": anchored_total, "split": split_total}, ensure_ascii=False))
    return 0


def _insert_marker(p, offset, sup, remove_char=False):
    """在第 offset 个字符前插入 sup；remove_char=True 时删掉该字符。"""
    nodes = []

    def walk(e):
        if e.text:
            nodes.append([e, "text"])
        for c in e:
            walk(c)
            if c.tail:
                nodes.append([c, "tail"])

    walk(p)
    acc = 0
    for owner, attr in nodes:
        text = getattr(owner, attr) or ""
        if offset <= acc + len(text):
            rel = offset - acc
            before, after = text[:rel], text[rel:]
            before = before.rstrip(' \t')
            if remove_char:
                after = after[1:]
            setattr(owner, attr, before)
            sup.tail = after
            if attr == "text":
                owner.insert(0, sup)
            else:
                owner.addnext(sup)
            return
        acc += len(text)
    sup.tail = None
    p.append(sup)


def _unwrap(el):
    parent = el.getparent()
    idx = parent.index(el)
    if el.text:
        if idx == 0:
            parent.text = (parent.text or "") + el.text
        else:
            prev = parent[idx - 1]
            prev.tail = (prev.tail or "") + el.text
    for child in list(el):
        el.remove(child)
        parent.insert(idx, child)
        idx += 1
    tail = el.tail or ""
    parent.remove(el)
    if idx == 0:
        parent.text = (parent.text or "") + tail
    else:
        parent[idx - 1].tail = (parent[idx - 1].tail or "") + tail


def _write_endnotes(build, endnotes_href, groups, css_href=None):
    out = [
        "<?xml version='1.0' encoding='utf-8'?>",
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
        'xml:lang="zh-CN" lang="zh-CN">',
        "<head>",
        '<meta charset="utf-8"/>',
        "<title>注释</title>",
        f'<link rel="stylesheet" type="text/css" href="{css_href or "stylesheet.css"}"/>',
        "</head>",
        '<body class="calibre">',
        '<section class="endnotes">',
        "<h1>注释</h1>",
    ]
    for href, title, seq in groups:
        out.append(f"<h2>{xml_escape(title)}</h2>")
        for k, inner, note_id, ref_id in seq:
            out.append(
                f'<p class="endnote" id="{note_id}" epub:type="footnote">'
                f'<a class="num" href="{Path(href).name}#{ref_id}">{k}</a> {inner}'
                f'<a class="back" role="doc-backlink" href="{Path(href).name}#{ref_id}">\u21a9</a></p>'
            )
    out += ["</section>", "</body>", "</html>", ""]
    p = build / endnotes_href
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(out), encoding="utf-8", newline="\n")


def _append_nav_link(build, opf_tree, href, title):
    items = manifest(opf_tree.getroot())
    nav_href = next((it.get("href") for it in items.values() if "nav" in (it.get("properties") or "").split()), None)
    if not nav_href:
        return
    nav_path = build / nav_href
    if not nav_path.exists():
        return
    nd = parse_xhtml(nav_path)
    ol = nd.getroot().find(f".//{q(XHTML, 'ol')}")
    if ol is not None and not any(href in (li.find(q(XHTML, "a")).get("href") or "") for li in ol.findall(q(XHTML, "li")) if li.find(q(XHTML, "a")) is not None):
        li = etree.SubElement(ol, q(XHTML, "li"))
        a = etree.SubElement(li, q(XHTML, "a"))
        a.set("href", rel_href(href, posixpath.dirname(nav_href)))
        a.text = title
    write_xhtml(nd, nav_path)
    ncx_href = next((it.get("href") for it in items.values() if it.get("media-type") == "application/x-dtbncx+xml"), None)
    if not ncx_href:
        return
    ncx_path = build / ncx_href
    if not ncx_path.exists():
        return
    nd = parse_xhtml(ncx_path)
    nav_map = nd.getroot().find(q(NCX, "navMap"))
    if nav_map is None:
        return
    play = max([int(np.get("playOrder") or 0) for np in nav_map.findall(q(NCX, "navPoint"))] or [0]) + 1
    np = etree.SubElement(nav_map, q(NCX, "navPoint"))
    np.set("id", "nav-endnotes")
    np.set("playOrder", str(play))
    label = etree.SubElement(np, q(NCX, "navLabel"))
    etree.SubElement(label, q(NCX, "text")).text = title
    etree.SubElement(np, q(NCX, "content")).set(
        "src", rel_href(href, posixpath.dirname(ncx_href)))
    write_xhtml(nd, ncx_path)


# ---------------------------------------------------------------- main
def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="中文 EPUB / Kindle 精排工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("inspect", help="体检 EPUB，输出摘要")
    p.add_argument("book")
    p.add_argument("--json", action="store_true")
    p.add_argument("--keep", action="store_true")
    p.add_argument("--tmpdir")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("fix", help="注释移到书末 + EPUB3 重建 + CSS")
    p.add_argument("book")
    p.add_argument("out")
    p.add_argument("--css", help="追加的 CSS 文件（如 assets/kindle-zh.css）")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--keep-build", action="store_true")
    p.add_argument("--no-prune", action="store_true")
    p.set_defaults(func=cmd_fix)

    p = sub.add_parser("tidy", help="压平章题转标题 + 标点空格整理 + 断句合并")
    p.add_argument("book")
    p.add_argument("--out", help="输出文件（默认原地改写）")
    p.add_argument("--no-headings", action="store_true")
    p.add_argument("--no-polish", action="store_true")
    p.add_argument("--no-join", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_tidy)

    p = sub.add_parser("notes", help="把被拍平在正文里的页脚注移到书末")
    p.add_argument("book")
    p.add_argument("--out", help="输出文件（默认原地改写）")
    p.add_argument("--title", default="注释")
    p.add_argument("--css")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_notes)

    p = sub.add_parser("check", help="校验 ZIP/链接/注释/正文/EPUBCheck")
    p.add_argument("book")
    p.add_argument("--compare", help="原书 EPUB，用于正文完整性对比")
    p.add_argument("--max-diff", type=float, default=0.05)
    p.add_argument("--epubcheck", action="store_true")
    p.add_argument("--jar")
    p.add_argument("--tmpdir")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("epubcheck", help="运行/安装 EPUBCheck")
    p.add_argument("book")
    p.add_argument("--jar")
    p.add_argument("--install", action="store_true")
    p.set_defaults(func=cmd_epubcheck)

    p = sub.add_parser("kindle", help="Calibre 转 AZW3")
    p.add_argument("book")
    p.add_argument("--output")
    p.add_argument("--profile", default="kindle_pw3")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_kindle)

    args = ap.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
