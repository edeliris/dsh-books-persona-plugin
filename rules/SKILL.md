---
name: books-persona
description: Books 预设规则：中文 EPUB/Kindle 精排与扫描书 OCR 的分流、修复顺序、验收标准与环境要求。
---

# Books persona 规则（电子书精排）

本 skill 是 Books 预设电子书规则的唯一来源；与全局规则冲突时以本文件为准。

## 0. 输入分流

先判断输入，再选流程：

| 输入 | 走哪条流程 |
|---|---|
| 已有 EPUB，只想修结构/注释/版式 | `epub-kindle` skill：`inspect` → 分支修复 → `check` → `kindle` |
| 扫描 PDF（图片型、竖排、OCR 文本层不可用） | `scan-book-ocr` skill：OCR → 页序/分章 → 逐章视觉校对 → 合书 → 再用 `epub-kindle` 校验/转 AZW3 |
| 扫描 PDF 且只要纯文本 | `pdf` skill 的 PP-OCRv6，不必上 EPUB 流水线 |

## 1. 已有 EPUB 修复流程

`inspect` 拿风险标记 → 按分支处理 → `check` → `kindle`。

| 风险标记 | 处理 |
|---|---|
| `notes.flat` | `notes`：把被 Calibre 拍平的页脚注移到书末 |
| `text.split` | `tidy`：压平章题转标题、标点空格整理、断句合并 |
| `notes.inline` / `notes.stale-links` | `fix`：标准 aside 结构抽到书末 |
| `epub2` / `nav.missing` / `cover.missing` / `modified.missing` / `a11y.missing` | `fix` 自动补齐 |
| `css.*` | `fix --css <epub-kindle>/assets/kindle-zh.css` |

- 拍平书顺序：`fix` → `notes` → `tidy`。`notes` 会读原书的 `<sup>` 作为引用锚点，别先跑 `tidy`（它会把段落合并，锚点就找不回来了）。
- 解包后统一把 OPF 所在目录扁平化到根并改写 `container.xml`；`OEBPS/` 嵌套书与根级 OPF 书走同一套路径，输出 OPF 在根。
- 版式只改 `assets/kindle-zh.css` 与脚本参数；不即兴写 CSS，不在正文写 px/pt。
- 只读检查（inspect / check / epubcheck）直接跑；结构或内容改动（删推广图、改书名作者、合并章节）先说明影响并取得确认。

## 2. 扫描 PDF 新书流程

1. **盘点**：页数、开本、竖排/横排、目录、印刷页码规则；原始 PDF 只读。
2. **全书 OCR**：
   - PP-OCRv6（`pdf` skill）：全书 0° + 180° 两遍；负责文字/分栏，便宜、快。
   - MiniCPM-OCR（`minicpm-ocr` skill）：全书版面块；负责阅读顺序、`vertical_text`/`paragraph_title`/页眉页脚/图片表格标签；贵，约 2.2k tokens/页。
   - MiniCPM 的文字准确率通常不如 PP-OCR，**不要单用** MiniCPM 定字。
3. **页文本融合**：MiniCPM 定段落顺序，PP 两遍高置信列做字符级校正。
4. **页序与分章**：
   - 台版竖排右起常见扫描顺序是 `2,1,4,3,6,5…`，阅读顺序按每两页交换成 `1,2,3,4…`。
   - 章界优先用页眉/页脚的章节名分组；标题页、空白页、照片插页单独判断。
   - 页脚 OCR 页码只能作参考，**不要用固定 `PDF 页 - 偏移` 公式**；插图页会让偏移变化。
5. **导出章包**：每章一个 Markdown，含 `<!-- PAGES: ... -->`、当前文本、`[[IMG:path|caption]]` 插图标记。
6. **逐章视觉校对**：按 PAGES 用 PyMuPDF 渲染 150–200 dpi 原页 → 对照；补漏字/漏段、删重复/幻觉、标 `#/##/###`；输出 `sNN.fixed.md`。有子代理时按章并行，没有则串行。
7. **合书**：删跨章搬页/重复段、搬回边界页、统一繁简和术语；用 `scan-book-ocr` 的构建脚本重建 EPUB，章/节两级目录，保留插图。
8. **验收**：EPUBCheck 0 error/0 warning；`check` PASS；图片引用 0 缺失；标记数不变；抽检章首/节标题/插图。

## 3. 完成标准

1. EPUBCheck **0 error / 0 warning**（先找现成 jar，找不到才 `--install`）。
2. `check` 打印 `结论: PASS`；注释 noteref = 书末锚点 = 回链数。
3. 扫描书另加：每章都有 `PAGES`、`#` 章题、`##` 节标题；`[[IMG:]]` 数与源稿一致；跨章重复为 0。
4. 渲染抽检 4 张图：章首、正文、插图/表格、目录。
5. 未修项清单带页码/数字；不把“未核对”写成“已修好”。
6. 结论以读回的文件与日志为准；没读回 = 没完成。

## 4. 环境与依赖

- **Python 3.10+**：`lxml`、`Pillow`；扫描书另需 `PyMuPDF`。
- **EPUBCheck**：脚本按 `--jar` → `EPUBCHECK_JAR` → skill 的 `tools/epubcheck/` → 当前目录及常见位置查找；都没有时用 `epubcheck --install`。
- **Calibre**：`ebook-convert` 在 `PATH`，或设 `EBOOK_CONVERT` 指向可执行文件；仅 `kindle` 子命令需要。
- **OCR**：PP-OCRv6 与 MiniCPM 由 `pdf` / `minicpm-ocr` skill 提供；token 由这些 skill 自己管理，本插件不保存 token。
- 产物进独立 `output/<书名>/`，原书只读；回滚靠脚本重跑，不覆盖原书。
- 受限沙箱里 Calibre 可能因临时目录被拒（WinError 5）；放宽权限或在本机终端执行。

## 5. 上下文纪律

- 主代理只读统计、章包路径、校对报告；整本正文不进主上下文。
- 视觉校对优先交给子代理；每章只返回改动摘要、缺段、不确定项。
- 已有 EPUB 修复仍按 `epub-kindle` 的省 token 纪律：只看 `inspect` 摘要与抽样页面。
