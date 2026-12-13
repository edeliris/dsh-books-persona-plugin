---
name: epub-kindle
description: 中文 EPUB / Kindle 电子书精排与修复：体检结构、把正文夹注整理到书末、修错链、EPUB 3 重建、中文排版 CSS、打包与 EPUBCheck、转 AZW3。当用户要检查或修复 EPUB、把注释移到书末、套用中文版式、生成 Kindle 可读文件时使用。
---

# EPUB → Kindle 精排流水线

**核心：先体检，按风险标记分支处理；正文不进上下文；EPUBCheck 0 error 才算完成。**

> 输入是扫描 PDF、需要 OCR/页序重建/逐章视觉校对时，先走 `scan-book-ocr` skill，再回到本 skill 做 check/kindle。本 skill 只负责已有 EPUB 的结构修复与精排。

工具是单文件脚本，七个子命令：

| 子命令 | 作用 | 输出 |
|---|---|---|
| `inspect` | 体检 | 摘要 + 风险标记 |
| `fix` | 注释归并 + EPUB3 重建 + CSS | 新 EPUB + JSON 统计 |
| `notes` | 把被拍平的页脚注移到书末 | 新 EPUB + JSON 统计 |
| `tidy` | 压平章题转标题 + 标点空格整理 + 断句合并 | 新 EPUB + JSON 统计 |
| `check` | ZIP/链接/注释/正文/EPUBCheck | PASS/FAIL |
| `epubcheck` | 运行 EPUBCheck（先找本机已有 jar） | 校验结果 |
| `kindle` | Calibre 转 AZW3 | Kindle 文件 |

`<skill>` = 本 skill 所在目录。

## 0. 速查

```bash
# 1 体检（先做，不要读正文）
python "<skill>/scripts/epub_kindle.py" inspect BOOK.epub

# 2 重排：夹注到书末 + 中文 CSS + EPUB3
python "<skill>/scripts/epub_kindle.py" fix BOOK.epub OUT.epub \
  --css "<skill>/assets/kindle-zh.css"

# 3 仅当体检有 notes.flat / text.split（Calibre 拍平的书）
python "<skill>/scripts/epub_kindle.py" notes OUT.epub
python "<skill>/scripts/epub_kindle.py" tidy OUT.epub

# 4 校验（必须 0 error；正文差值只应来自 [n] 标记）
python "<skill>/scripts/epub_kindle.py" check OUT.epub \
  --compare BOOK.epub --epubcheck

# 5 转 Kindle
python "<skill>/scripts/epub_kindle.py" kindle OUT.epub
```

EPUBCheck 不用预装：`epubcheck`/`check --epubcheck` 会先找本机已有的 `epubcheck.jar`（`--jar` → `EPUBCHECK_JAR` → skill `tools/` → 当前目录及其子目录常见位置）。都没有再装：

```bash
python "<skill>/scripts/epub_kindle.py" epubcheck any.epub --install
```

## 1. 体检

运行 `inspect BOOK.epub`。只看这几项：

- `版本`：2.0 需要升级；3.0 可只修内容。
- `注释`：`asides>0` = 夹在正文；`无id/错链疑点>0` = href 不可信，必须按文档位置重配。
- `结构`：nav/NCX/cover-image/modified/a11y 缺什么。
- `CSS`：px/pt、@page、无缩进。
- `文本`：`无句末标点` = 句子被段落切断；`疑似压平注释` = 页脚注混在正文里。
- `风险标记`：下一节的输入。

**完成标准**：拿到风险标记列表，确定走哪个分支。

## 2. 分支

| 风险标记 | 处理 |
|---|---|
| `notes.inline` / `notes.stale-links` | `fix`：抽注释到书末、按位置配对修错链 |
| `notes.flat` | `notes`：识别被拍平的页脚注（段首数字 + 注释正文），移到书末 |
| `text.split` | `tidy`：合并被段落切断的句子（先跑 `notes`，再跑 `tidy`） |
| `epub2` / `nav.missing` / `cover.missing` / `modified.missing` / `a11y.missing` | `fix` 自动补齐 |
| `css.fixed-units` / `css.no-indent` / `css.page-rule` | `fix --css .../kindle-zh.css` |
| `images.marker-tiny` | `fix` 自动删除未引用图标 |
| 只有 `css.page-rule` 等非阻塞项 | 可不处理；EPUBCheck 通过即可 |

`fix` 会拒绝在“注释块数 ≠ 引用数”时静默修改，直接报错——这时先人工看一章，别绕过。

**完成标准**：`fix` 输出 `notes` 与 `note_chapters`；需要时补 `notes`/`tidy`；进入校验。

## 3. 三个子命令在做什么

**`fix`**（标准结构修复）

1. 按文档顺序把 `aside[epub:type=footnote]`（含多看式）与 noteref 一一配对，**不信 href**；替换为 `[n]` 上标并生成书末注释（按上一个 h1 分组）。
2. 保留元素 `tail` 文本（曾因此丢 2.5 万字，脚本已内置）。
3. 修 `opf:scheme`、`opf:role`/`opf:file-as`、NCX UID；补 `nav`、`cover-image`、`dcterms:modified`、无障碍元数据。
4. 修正图片扩展名与 media-type（同时改 `*.html`/`*.xhtml`/`*.css` 里的引用）；给含 `<svg>` 的 XHTML 补 `properties="svg"`。
5. 追加 CSS 到**页面实际 `<link>` 的主样式表**；清理未被引用的图片与注释图标。
6. 规范打包（`mimetype` 第一项、不压缩）。
7. OPF 在 `OEBPS/` 等子目录时，先把该目录扁平化到根并改写 `container.xml`；后续路径统一按根解析，输出 OPF 在根。

可选参数：`--dry-run` 先看统计；`--keep-build` 保留解包目录；`--no-prune` 不删图片。

**`notes`**（页脚注被拍平的书）

Calibre 常把页脚注拍平成普通段落：段首 1～2 位数字 + 注释正文，夹在句子中间。`notes` 按文档顺序识别、在上一段末尾插 `[n]`（`epub:type="noteref"`），全部移到书末按章分组，并补 nav/NCX 条目。识别规则排除章题、短标题、4 位年份；只有编号的段落与下一段合并。
引用点优先级：原书 `<sup>`（含已失效的 `filepos` 链接）→ 正文里的行内脚注编号（`番禺通事2`、`心甜。”I`）→ 注释里能在同页正文找到的术语 → 段末。旧上标与行内编号一并替换成 `[n]`；注释与正文粘连（`1 ［粤方言］胳肢窝。发达上岸就靠你。`）时按首个 `。` 切开，剩余文字留在正文。
注释页放在首章所在目录，沿用原大小写；`--css` 追加到现有主样式表，不再只写一个不存在的链接。

**`tidy`**（文本层整理，可重复跑）

1. 压平章题（`14黑白牛` 这类段落）转 `h2.section-title`，起新页，补 nav/NCX。
2. 删 CJK 之间多余空格、半角标点转全角、ASCII 引号转中文引号。已存在的 `“”‘’` 一律不动——源文本引号方向可能本身是错的，自动翻转会把正确段落改坏。
3. 合并被段落切断的句子：上段以 `，、；` 或汉字/破折号结尾、下段紧接时合并；诗歌短行、章节标题、下段以 `“` 起头的不合并；注释段不参与。

可选参数：`--dry-run`、`--no-headings`、`--no-polish`、`--no-join`、`--out`。

**完成标准**：`notes` 的 `moved` 等于体检的“疑似压平注释”；`tidy` 的 `join`/`heading` 与体检数字对得上。

## 4. 校验

```bash
python "<skill>/scripts/epub_kindle.py" check OUT.epub --compare BOOK.epub --epubcheck
```

PASS 条件：

- EPUBCheck：0 error / 0 warning。
- 内部链接全通；注释 `refs == 书末锚点`；回链 0 错。
- 正文对比：按**全书正文总字数**比较（不再按文件名配对，`endnotes.xhtml` 这类新增文件不会误报）；书末注释区不计入正文，差值只应来自 `[n]` 与回链，比例 < 5%。
- ZIP：`mimetype` 第一项且 STORED。

失败先查 `references/pitfalls.md`，不要反复试错。

**完成标准**：终端打印 `结论: PASS`。

## 5. 转 Kindle

```bash
python "<skill>/scripts/epub_kindle.py" kindle OUT.epub
```

- 默认 `--output-profile kindle_pw3`，输出同名 `.azw3`；封面、目录、注释链接随文件走。
- **DSH 沙箱下 Calibre 会因临时目录 WinError 5 失败**：需要一次性「完全权限」，或让用户在本机终端执行。
- 需要 Enhanced Typesetting / KFX：装 Kindle Previewer 4 + Calibre 的 KFX Output 插件，不在本脚本内。
- 需要真机视觉验收：Kindle Previewer 不在脚本内，必须人工看封面、目录、注释往返、图片、字号切换。

**完成标准**：AZW3 生成且 `ebook-meta` 标题/作者正确。

## 6. 交付

给用户三样：EPUB、AZW3、简短说明（改了什么、验证数字、未做的验收）。原书只读，产物放独立目录。

交付前固定四步，缺一不算完成：

1. EPUBCheck 0 error / 0 warning；
2. `check` 打印 PASS；
3. 渲染抽检 4 张图（章首、正文含 `[n]`、书末注释、目录），确认断句与注释真的分开了；
4. 未修项清单（带数字），例如“源文本词序错乱 N 处未修”。

## 7. 省 token 纪律

- 不读整本 XHTML；只读 `inspect` 摘要，必要时抽 1 章看结构。
- 不把正文/注释贴进对话；只贴统计、路径、PASS/FAIL。
- 一次只改一类问题；先 `--dry-run` 再落盘。
- 批量书：逐本 `inspect` → 只对 flags 非空的书 `fix` → 统一 `check`；写清单，不逐本讨论。
- 失败只查 `references/pitfalls.md` 对应条目，不重新调研。

## 8. 参考（按需加载）

- `references/kindle-rules.md`：EPUB 3.3 / Kindle 格式链 / KDP 中文限制 / 封面目录注释规则 / 中文排版参数。
- `references/pitfalls.md`：踩过的坑与修复命令（tail 丢失、NCX UID、opf:scheme、图片扩展名、SVG 声明、Calibre 沙箱、注释拍平、断句、章题压平）。

## 9. 不适用 / 上游

- **扫描 PDF 从零生成新书**：先走 `scan-book-ocr` skill（OCR → 页序 → 逐章视觉校对 → 合书），再用本 skill `check`/`kindle`。
- 已有 EPUB 的从零重排/生成模板：不在本 skill 范围。
- KDP 上架合规检查（先读 `kindle-rules.md` 的中文限制；简体中文没有官方 KDP 电子书路径）。
- 词序级校对（OCR 造成的字词错乱、缺字），需要对照纸书或更好的文本源；`tidy` 只处理标点、空格、段落边界。
