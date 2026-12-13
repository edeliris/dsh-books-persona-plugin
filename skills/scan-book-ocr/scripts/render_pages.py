# -*- coding: utf-8 -*-
"""按 PDF 页清单渲染 PNG，供视觉校对。"""
import argparse
import re
from pathlib import Path

import fitz


def expand(spec):
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("pages", help="如 24,27,26 或 24-40")
    ap.add_argument("outdir")
    ap.add_argument("--dpi", type=int, default=180)
    ap.add_argument("--prefix", default="p")
    args = ap.parse_args()
    doc = fitz.open(args.pdf)
    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)
    for p in expand(args.pages):
        page = doc[p - 1]
        pix = page.get_pixmap(dpi=args.dpi)
        target = out / f"{args.prefix}{p:03d}.png"
        pix.save(target)
        print(target, pix.width, pix.height)


if __name__ == "__main__":
    main()
