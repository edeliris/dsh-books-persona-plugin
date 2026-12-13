# -*- coding: utf-8 -*-
"""从校对稿 sNN.md 重建 EPUB：h1/h2/h3、两级目录、插图、封面。"""
import argparse
import datetime
import re
import uuid
import zipfile
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape as esc

IMG_RE = re.compile(r"^\[\[IMG:([^|\]]+)(?:\|([^\]]*))?\]\]$")


def parse(path, simplify):
    lines = path.read_text(encoding="utf-8").splitlines()
    title = ""
    blocks = []
    for line in lines:
        s = line.strip()
        if not s or s.startswith("<!--"):
            continue
        if s.startswith("# "):
            title = s[2:].strip()
        elif s.startswith("### "):
            blocks.append(("h3", s[4:].strip()))
        elif s.startswith("## "):
            blocks.append(("h2", s[3:].strip()))
        elif m := IMG_RE.match(s):
            blocks.append(("img", (m.group(1).strip(), (m.group(2) or "").strip())))
        else:
            blocks.append(("p", s))
    if simplify:
        from opencc import OpenCC
        import zhconv
        cc = OpenCC("t2s")

        def conv(x):
            return cc.convert(zhconv.convert(x, "zh-cn")).replace("衹", "只")
    else:
        def conv(x):
            return x
    out = []
    for k, v in blocks:
        if k == "img":
            out.append((k, (v[0], conv(v[1]))))
        else:
            out.append((k, conv(v)))
    return conv(title), out


def section_xhtml(title, blocks, sid):
    body = [f'  <h1 id="top">{esc(title)}</h1>']
    h2n = h3n = 0
    h2list = []
    for kind, val in blocks:
        if kind == "p":
            body.append(f"  <p>{esc(val)}</p>")
        elif kind == "h2":
            h2n += 1
            h3n = 0
            h2list.append((h2n, val))
            body.append(f'  <h2 id="sec{h2n}">{esc(val)}</h2>')
        elif kind == "h3":
            h3n += 1
            body.append(f'  <h3 id="sec{h2n}_{h3n}">{esc(val)}</h3>')
        else:
            src, cap = val
            body.append(f'  <figure><img src="../{esc(src)}" alt="{esc(cap or "原书插图")}"/>'
                        + (f"<figcaption>{esc(cap)}</figcaption>" if cap else "") + "</figure>")
    name = f"text/{sid}.xhtml"
    xhtml = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{LANG}" lang="{LANG}">
<head><meta charset="utf-8"/><title>{esc(title)}</title>
<link rel="stylesheet" type="text/css" href="../css/kindle.css"/></head>
<body epub:type="chapter">
{chr(10).join(body)}
</body></html>
"""
    return name, title, xhtml, h2list


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--proof", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--image-root", required=True, help="相对路径基准目录，例如 full")
    ap.add_argument("--cover", required=True)
    ap.add_argument("--css", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--author", required=True)
    ap.add_argument("--publisher", default="")
    ap.add_argument("--lang", default="zh-CN")
    ap.add_argument("--uid", default="")
    ap.add_argument("--note", default="")
    ap.add_argument("--simplify", action="store_true")
    ap.add_argument("--order", default="", help="逗号分隔的 sNN 顺序；默认按文件名")
    args = ap.parse_args()

    global LANG
    LANG = args.lang
    proof = Path(args.proof)
    image_root = Path(args.image_root)
    files = [proof / f"{x}.md" for x in args.order.split(",")] if args.order else sorted(proof.glob("s*.md"))
    sections = []
    for p in files:
        title, blocks = parse(p, args.simplify)
        sections.append((p.stem, title, blocks))

    # 图片路径解析
    images = {}
    for sid, title, blocks in sections:
        for kind, val in blocks:
            if kind != "img":
                continue
            src = val[0]
            if not src.startswith("images/"):
                src = "images/" + Path(src).name
            cands = [image_root / src, image_root.parent / src]
            real = next((c for c in cands if c.exists()), None)
            if real is None:
                raise SystemExit(f"missing image: {sid} {src}")
            images[src] = real

    # 章节 XHTML
    xsecs = []
    for sid, title, blocks in sections:
        name, title, xhtml, h2s = section_xhtml(title, blocks, sid)
        xsecs.append({"sid": sid, "name": name, "title": title, "xhtml": xhtml, "h2": h2s})

    nav_lines = []
    ncx = []
    seq = 0
    for sec in xsecs:
        sid = sec["sid"]
        if sec["h2"]:
            sub = "\n".join(f'      <li><a href="text/{sid}.xhtml#sec{i}">{esc(t)}</a></li>' for i, t in sec["h2"])
            nav_lines.append(f'    <li><a href="text/{sid}.xhtml">{esc(sec["title"])}</a><ol>\n{sub}\n    </ol></li>')
        else:
            nav_lines.append(f'    <li><a href="text/{sid}.xhtml">{esc(sec["title"])}</a></li>')
        seq += 1
        parent = seq
        children = []
        for i, t in sec["h2"]:
            seq += 1
            children.append(f'<navPoint id="n{seq}" playOrder="{seq}"><navLabel><text>{esc(t)}</text></navLabel>'
                            f'<content src="{sec["name"]}#sec{i}"/></navPoint>')
        ncx.append(f'<navPoint id="n{parent}" playOrder="{parent}"><navLabel><text>{esc(sec["title"])}</text>'
                   f'</navLabel><content src="{sec["name"]}"/>{"".join(children)}</navPoint>')

    nav = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{LANG}" lang="{LANG}">
<head><meta charset="utf-8"/><title>目录</title></head>
<body><nav epub:type="toc" id="toc"><h1>目录</h1><ol>
{chr(10).join(nav_lines)}
</ol></nav>
<nav epub:type="landmarks" hidden="hidden"><ol>
<li><a epub:type="cover" href="cover.xhtml">封面</a></li>
<li><a epub:type="toc" href="nav.xhtml#toc">目录</a></li>
<li><a epub:type="bodymatter" href="text/{xsecs[0]["sid"]}.xhtml">正文</a></li>
</ol></nav></body></html>
"""
    uid = args.uid or ("urn:uuid:" + str(uuid.uuid4()))
    ncx_doc = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" xml:lang="{LANG}">
<head><meta name="dtb:uid" content="{uid}"/><meta name="dtb:depth" content="2"/></head>
<docTitle><text>{esc(args.title)}</text></docTitle><navMap>{''.join(ncx)}</navMap></ncx>
"""
    image_items = "\n".join(f'<item id="img{i}" href="{src}" media-type="image/{src.rsplit(".", 1)[-1].lower().replace("jpg", "jpeg")}"/>'
                            for i, src in enumerate(sorted(images), 1))
    section_items = "\n".join(f'<item id="{s["sid"]}" href="{s["name"]}" media-type="application/xhtml+xml"/>' for s in xsecs)
    spine = "\n".join(f'<itemref idref="{s["sid"]}"/>' for s in xsecs)
    publisher_el = (f"<dc:publisher>{esc(args.publisher)}</dc:publisher>"
                    if args.publisher.strip() else "")
    today = datetime.date.today().isoformat()
    modified = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id" xml:lang="{LANG}">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="pub-id">{uid}</dc:identifier>
<dc:title>{esc(args.title)}</dc:title>
<dc:creator id="creator">{esc(args.author)}</dc:creator>
<meta refines="#creator" property="role" scheme="marc:relators">aut</meta>
<dc:language>{LANG}</dc:language>
{publisher_el}
<dc:date>{today}</dc:date>
<meta property="dcterms:modified">{modified}</meta>
<meta name="cover" content="cover-image"/>
<meta property="schema:accessMode">textual</meta>
<meta property="schema:accessModeSufficient">textual</meta>
<meta property="schema:accessibilityFeature">structuralNavigation</meta>
<meta property="schema:accessibilityHazard">none</meta>
</metadata>
<manifest>
<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
<item id="css" href="css/kindle.css" media-type="text/css"/>
<item id="cover-image" href="images/cover.jpg" media-type="image/jpeg" properties="cover-image"/>
<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>
<item id="titlepage" href="title.xhtml" media-type="application/xhtml+xml"/>
<item id="note" href="note.xhtml" media-type="application/xhtml+xml"/>
{image_items}
{section_items}
</manifest>
<spine toc="ncx" page-progression-direction="ltr">
<itemref idref="cover"/><itemref idref="titlepage"/><itemref idref="note"/><itemref idref="nav"/>
{spine}
</spine>
<guide>
<reference type="cover" title="封面" href="cover.xhtml"/>
<reference type="toc" title="目录" href="nav.xhtml"/>
<reference type="text" title="正文" href="text/{xsecs[0]['sid']}.xhtml"/>
</guide></package>
"""
    cover = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{LANG}" lang="{LANG}">
<head><meta charset="utf-8"/><title>封面</title></head>
<body epub:type="cover" class="cover"><img src="images/cover.jpg" alt="封面"/></body></html>
"""
    titlepage = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{LANG}" lang="{LANG}">
<head><meta charset="utf-8"/><title>书名页</title><link rel="stylesheet" type="text/css" href="css/kindle.css"/></head>
<body epub:type="titlepage"><h1>{esc(args.title)}</h1><p class="no-indent">{esc(args.author)} 著</p><p class="no-indent">{esc(args.publisher)}</p></body></html>
"""
    note = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{LANG}" lang="{LANG}">
<head><meta charset="utf-8"/><title>版本说明</title><link rel="stylesheet" type="text/css" href="css/kindle.css"/></head>
<body epub:type="frontmatter"><h1>版本说明</h1><p>{esc(args.note or "本书由扫描 PDF 经 OCR、页序重建与逐章视觉校对整理而成。")}</p></body></html>
"""
    files = {
        "META-INF/container.xml": """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>
""",
        "OEBPS/content.opf": opf,
        "OEBPS/nav.xhtml": nav,
        "OEBPS/toc.ncx": ncx_doc,
        "OEBPS/css/kindle.css": Path(args.css).read_text(encoding="utf-8"),
        "OEBPS/cover.xhtml": cover,
        "OEBPS/title.xhtml": titlepage,
        "OEBPS/note.xhtml": note,
    }
    for s in xsecs:
        files[f"OEBPS/{s['name']}"] = s["xhtml"]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        zi = zipfile.ZipInfo("mimetype", date_time=(2026, 12, 13, 0, 0, 0))
        zi.compress_type = zipfile.ZIP_STORED
        z.writestr(zi, "application/epub+zip")
        for name, data in files.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 12, 13, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data.encode("utf-8"))
        info = zipfile.ZipInfo("OEBPS/images/cover.jpg", date_time=(2026, 12, 13, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, Path(args.cover).read_bytes())
        for src, real in images.items():
            info = zipfile.ZipInfo("OEBPS/" + src, date_time=(2026, 12, 13, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, real.read_bytes())
    print("EPUB", out, out.stat().st_size, "sections", len(xsecs), "images", len(images) + 1)


if __name__ == "__main__":
    main()
