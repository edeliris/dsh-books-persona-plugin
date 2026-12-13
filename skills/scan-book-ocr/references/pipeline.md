# 扫描书 OCR 流水线（实测记录）

本文件记录一次 346 页竖排繁体扫描件的实际做法与命令；换书时替换路径/书名即可。`<pdf-skill>`、`<minicpm-skill>` 指对应 skill 的安装目录。

## 1. 输入与盘点

- 原 PDF 只读：`<原书>.pdf`
- 346 页，约 370×550 pt，正文繁体竖排；PDF 文本层是 Internet Archive 的坏 OCR，不能直接用。
- 目录：出版者的话、序、自序、楔子、16 章、后记、附录。
- 印刷页与 PDF 页不固定：PDF 116 的页脚是 088；**不要用固定偏移公式**。

## 2. 全书 OCR

### 2.1 PP-OCRv6（文字/分栏）

```powershell
$env:PYTHONIOENCODING='utf-8'
python "<pdf-skill>\scripts\ppocr_v6.py" BOOK.pdf -o ocr-full0 --jsonl
```

- 0° 一遍 346 页；再用 `make_rot_pdf.py` 生成 180° 全书 PDF（140 dpi JPEG），跑第二遍。
- 单文件上限 50 MB；超过就拆成 `a/b` 两半分别跑。
- 结果：0° 121,196 字，180° 138,029 字；每页 `rec_texts`/`rec_polys`/`rec_scores`。
- 用途：高置信列做字符校正；不要拿它当阅读顺序（检测顺序是乱的）。

### 2.2 MiniCPM-OCR（结构/顺序/标题）

```powershell
# token 由 minicpm-ocr skill 自己读取；也可直接设环境变量
$env:MODELBEST_BASE_URL = 'https://api.modelbest.cn'
$env:MODELBEST_API_KEY = '<your-key>'
python "<minicpm-skill>\scripts\minicpm_ocr.py" BOOK.pdf -o minicpm-full --json --blocks
```

- 346 页，约 **761,545 tokens**（约 2.2k/页）；输出 `*.md`、`*.blocks.jsonl`、`raw.json`。
- 块标签：`vertical_text`、`paragraph_title`、`header`、`footer`、`number`、`image`、`table`、`vision_footnote`。
- 空页/照片页会是 `result_status=empty`；本次 7 页为空。
- 用途：段落顺序、章节名、图表 bbox；**单字准确率低于 PP-OCR**，不要单独用。

## 3. 页文本融合

- 每页用 MiniCPM 文本块拼出 `mtext`；PP 0°/180° 取高置信列（score≥0.72、非页码、非页眉页脚、竖排列按 x 降序）拼出 `pg0`/`pg180`。
- `SequenceMatcher` 对 `mtext` 与两路 PP 文本做字符级对齐；相同/等长替换段用 PP 字覆盖 MiniCPM 字。
- 图片/表格块保留 bbox，不把 bbox 内容写成正文。

## 4. 页序与分章（本项目的关键）

### 4.1 页序

台版竖排右起，扫描按跨页左→右存，PDF 顺序是：

```
2,1,4,3,6,5,8,7,...
```

阅读顺序 = 每两页交换：

```python
ordered = sorted(range(22, 347), key=lambda p: (p // 2, 0 if p % 2 else 1))
# 22/23 对：先 23 后 22；24/25 对：先 25 后 24……
```

不要用“偶数页-20 / 奇数页-22”算书页：插图插页会让偏移变化（本项目 offset 从 20 变到 28、42、50）。

### 4.2 分章

- 用页眉/页脚里的章节名分组，例如 `footer` 出现“柯达兹的奇蹟：U2飛行特訓”即第四章，`header/footer` 出现“金門砲戰”即第三章。
- 标题页/空白页/照片页没有页眉，按“前后最近的有名页 + 页面文字量”判断；首页只有标题（近空白）才跳过，首页已有正文必须保留。
- 前置页可能错装：本次「出版者的话」p9 起、p8 收尾；「序」p11→p10→p13→p12→p15；「自序」p14→p17→p16→p19。要按页脚文字和文意重排，不要套页码范围。

## 5. 章包格式

```markdown
<!-- PAGES: 24,27,26,29,28,... -->
# 第一章　遭遇米格机
## 三种空中警戒任务
正文……
[[IMG:images/p048_001.jpg|战机性能比较表]]
```

- `PAGES` 是阅读顺序下的 PDF 页，供校对代理渲染。
- 插图标记 `[[IMG:相对路径|图注]]` 必须保留；合书时按路径找图。
- 每章一包，长章（64 页）可再拆。

## 6. 逐章视觉校对

校对提示词要点（有子代理时分给各章）：

1. 读 `proof/README.md`；
2. 按 PAGES 用 PyMuPDF 渲染原页（150–200 dpi），`read_image` 查看；
3. 与当前文本逐段对照：补漏字/漏段、删重复/幻觉、修专名型号；
4. 标 `#` 章、`##` 节、`###` 下级标题；
5. 保留 `[[IMG:]]`，不动其他章节；
6. 输出 `sNN.fixed.md`，返回改动摘要、补回页码、不确定项、IMG 数量。

本次 8 个代理并行；第 15 章 64 页单独一个。校对稿在 `proof/*.fixed.md`。

## 7. 合书

1. 跨章重复：`scripts/check_proof.py` 查相邻章重复段；
2. 第六章尾误收第七章开头 → 从“九六八年初…”起删；
3. 第十一章尾误收第十二章开头 → 从“一九七五年初夏…”起删；
4. 第十六章开头误收第十五章末页 → 移到第十五章章末注之前；
5. 第十五章开头“分的海洋气候…”前补“航研所派员鉴定…台湾含盐”；
6. 第十六章末补原页 277 句“上帝为每个信奉祂的人…”。

合书后：

```powershell
python "...\scan-book-ocr\scripts\check_proof.py" proof\merged --image-root full
# dup_findings 0；img_refs=60 missing=0；h2 统计
```

## 8. 重建 EPUB

```powershell
python "...\scan-book-ocr\scripts\build_epub_from_proof.py" `
  --proof proof\merged --out output\BOOK.epub `
  --image-root full --cover full\_cover.jpg `
  --css "...\epub-kindle\assets\kindle-zh.css" `
  --title "战机的天空：雷霆、U2 到 IDF" --author "华锡钧" --publisher "天下文化" `
  --simplify --uid "urn:uuid:..."
```

生成：h1 章、h2 节、两级 nav/NCX、60 张插图、封面；本次 EPUB 4.62 MB。

## 9. 验收

```powershell
python "...\epub_kindle.py" check output\BOOK.epub --epubcheck --jar "...\epubcheck.jar"
```

本次结果：EPUBCheck 0 error / 0 warning；正文约 12.9 万字；98 个 h2；60 张插图；跨章重复 0；图片缺失 0。
