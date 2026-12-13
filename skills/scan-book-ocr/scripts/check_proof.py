# -*- coding: utf-8 -*-
"""校对稿检查：相邻章重复段、图片引用、标题统计、字数。"""
import argparse
import re
from difflib import SequenceMatcher
from pathlib import Path

IMG_RE = re.compile(r"\[\[IMG:([^|\]]+)(?:\|([^\]]*))?\]\]")
SUSPECT = ["五大五大", "经经过", "作战战", "Republi）", "无法政府"]


def read(sid, path):
    title = ""
    paras = []
    heads = []
    imgs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("<!--"):
            continue
        if s.startswith("# "):
            title = s[2:].strip()
        elif s.startswith("## "):
            heads.append(("h2", s[3:].strip()))
        elif s.startswith("### "):
            heads.append(("h3", s[4:].strip()))
        elif m := IMG_RE.search(s):
            imgs.append(m.group(1).strip())
        else:
            paras.append(re.sub(r"\s+", "", s))
    return {"sid": sid, "title": title, "paras": paras, "heads": heads, "imgs": imgs}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("proof")
    ap.add_argument("--image-root", required=True)
    args = ap.parse_args()
    proof = Path(args.proof)
    image_root = Path(args.image_root)
    files = sorted(proof.glob("s*.md"))
    data = [read(p.stem, p) for p in files]
    total = sum(len(d["paras"]) for d in data)
    chars = sum(len("".join(d["paras"])) for d in data)
    h2 = sum(1 for d in data for k, _ in d["heads"] if k == "h2")
    h3 = sum(1 for d in data for k, _ in d["heads"] if k == "h3")
    print(f"files={len(data)} paragraphs={total} chars={chars} h2={h2} h3={h3}")

    missing = []
    for d in data:
        for src in d["imgs"]:
            cand = [image_root / src, image_root.parent / src]
            if not any(c.exists() for c in cand):
                missing.append((d["sid"], src))
    print(f"img_refs={sum(len(d['imgs']) for d in data)} missing={len(missing)}")
    for x in missing[:20]:
        print("MISSING", x)

    dup = 0
    for d in data:
        seen = set()
        for p in d["paras"]:
            if p in seen:
                print("INTRA", d["sid"], p[:70])
                dup += 1
            seen.add(p)
    for a, b in zip(data, data[1:]):
        for p in a["paras"]:
            for q in b["paras"]:
                if p == q:
                    print(f"CROSS {a['sid']}->{b['sid']}", p[:70])
                    dup += 1
                    break
                if len(p) > 30 and abs(len(p) - len(q)) < 8 and SequenceMatcher(None, p, q).ratio() > 0.92:
                    print(f"CROSS {a['sid']}->{b['sid']} near", p[:60], "||", q[:60])
                    dup += 1
                    break
    print("dup_findings", dup)
    for d in data:
        text = "".join(d["paras"])
        for s in SUSPECT:
            if s in text:
                print("SUSPECT", d["sid"], s)
    raise SystemExit(1 if missing else 0)


if __name__ == "__main__":
    main()
