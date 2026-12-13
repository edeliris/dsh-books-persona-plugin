# 踩坑与修复命令

> 来自 2026-12-13《九诗心》重排实战。遇到 FAIL 先查这里，不重新调研。

## 1. 注释替换后正文变短（tail 丢失）

**现象**：替换 `<sup>` 后总字数少几万；例如首版少了 25,948 字。
**原因**：`<sup>` 的 `tail` 是它后面的正文（如“的观念。”），`replace()` 时被丢掉。
**修法**（脚本已内置）：

```python
new_sup.tail = sup.tail          # 替换前保存
parent.replace(sup, new_sup)
# 删除 aside 时同样把 aside.tail 转给前一个兄弟或 parent.text
```

验证：`check --compare 原书`，差值应等于 `[n]` 标记字符数。

## 2. 108 条注释引用指错

**现象**：`asides=541, refs=541`，但 108 条 ref 是重复引用，指向旧 id；对应位置旁边的注释块没有 id。
**修法**：按文档顺序把第 i 个 aside 配给第 i 个 noteref，不信任 `href`；脚本在数量不一致时拒绝修改。

## 3. EPUBCheck：`opf:scheme` / `opf:role` / `opf:file-as` 不允许

**原因**：OPF 声明 version 3.0，但保留 OPF2 属性。
**修法**：
- 所有 `dc:identifier` 去掉 `opf:scheme`；
- `dc:creator`/`dc:contributor` 去掉 `opf:role`/`opf:file-as`，creator 改用：

```xml
<dc:creator id="creator">作者</dc:creator>
<meta refines="#creator" property="role" scheme="marc:relators">aut</meta>
<meta refines="#creator" property="file-as">作者</meta>
```

## 4. EPUBCheck：NCX identifier 不匹配

**原因**：OPF identifier 改成 `urn:uuid:...`，NCX `meta name="dtb:uid"` 还是裸 uuid。
**修法**：先改 OPF，再按 OPF 的 identifier 同步 NCX 的 `dtb:uid`。

## 5. EPUBCheck：`property "svg" should be declared`

**原因**：XHTML 里有内嵌 `<svg>`，manifest 项没写 `properties="svg"`。
**修法**：给该 XHTML 的 manifest item 加 `properties="svg"`。

## 6. EPUBCheck：图片 media-type 与内容不符

**现象**：`tgchannels.jpg` 实际是 PNG，报 OPF-029 / PKG-022。
**修法**：按文件头判断真实格式，改名（.jpg→.png），同步 manifest href/media-type 与所有 XHTML/CSS 引用。

## 7. Calibre 转换 WinError 5 / 临时目录被拒

**现象**：`ebook-convert` 在 DSH 沙箱里失败：`PermissionError: [WinError 5] ... tempfile.mkdtemp`；`calibredb` 报命名互斥体拒绝。
**修法**：
- 给这次命令一次性「完全权限」；或
- 让用户在本机普通终端运行；或
- 在 DSH 里只做静态校验（EPUBCheck 可正常运行）。
不要改沙箱 ACL、不要手删 deny ACE。

## 8. `ebook-polish --cleanup` 不存在

**现象**：Calibre 9.17 报 `no such option: --cleanup`。
**修法**：升级到 9.20+；或用 `calibre-debug -e` 调内部检查；或只用本脚本的 `check`。

## 9. GitHub 下载失败、pip 临时目录失败

- PowerShell/Schannel 访问 GitHub 证书报错，Python 的 OpenSSL 正常；下载优先用 Python 或国内 pip 镜像。
- DSH 沙箱会拦 pip 在 `tempfile.mkdtemp` 目录里写文件；`pip download epubcheck` 用「完全权限」跑。
- EPUBCheck 用 PyPI wheel（`pip download epubcheck`）解包，内置 `epubcheck.jar` + `lib/`，不需要 GitHub。

## 10. 多看式注释（Duokan）

**特征**：`aside epub:type="footnote"` + `<ol class="duokan-footnote-content">`；引用点是 `<sup><a epub:type="noteref"><img .../></a></sup>`，图片 `alt` 和 `zy-footnote` 重复整段注释。
**处理**：抽 aside 文本；引用点换成 `[n]`；删图标与属性；注释移到书末，按上一 h1 分组。

## 11. 版权页推广图

**现象**：版权页尾部夹带 Telegram/频道二维码图（可能 700 KB+）。
**处理**：只在用户确认后删除；版权信息（书名/作者/出版社/ISBN/字数）保留。脚本默认不动内容，只做结构/版式。

## 12. 工作目录 / 临时目录

- 不要在 Calibre 书库的书目录里建临时目录（ACL 可能拒绝）。
- 脚本默认在当前目录下 `.epub_kindle_tmp/` 工作；必要时用 `--tmpdir` 指定。
- 原书只读；产物放独立 `output/`。

## 13. 页脚注被拍平成正文段落（notes.flat）

**现象**：`inspect` 报 `refs=0 asides=0`，但正文里夹着 `1 ［粤方言］…`、`1粤民歌《唔好死》唱词。` 这类段落，读者看到注释和小说混排。
**原因**：Calibre 转换把原书页脚注直接写成 `<p>`，丢失了 noteref/aside 结构。
**修法**：`notes` 子命令。识别 = 段首 1～2 位数字 + 非空正文（排除章题 `span.calibre1`、短标题、4 位年份）；在原位置上一段末尾插 `[n]`，全部移到书末按章分组，补 nav/NCX。
**坑**：整段只有编号（`1`）时注释正文掉到了下一段——先合并再识别；`1 1898年…` 中间的半角空格不能先删，否则会被 4 位年份规则跳过。

## 14. 句子被段落切断（text.split）

**现象**：`……被契家姐` / `称作“假眼皮”。` 两段；或 `……在我头上身` / `上插戴齐全`。
**原因**：原书按版面断行，转换后段落边界落在句子中间。
**修法**：`tidy` 的合并规则——上段以 `，、；` 结尾，或上段以汉字结尾且下段以汉字/`——` 起头，才合并；诗歌短行（以 `--`、`,` 结尾或不足 20 字）、章节标题、下段以 `“` 起头的不合并；注释段不参与。段间夹的空白 `<div>` 一并删掉。
**验证**：合并只搬段落边界，全文非空白字数必须不变。

## 15. 章节标题被压平（`14黑白牛`）

**现象**：目录编号跳号（缺 14/16/18/19），正文里出现 `14黑白牛` 这样的短段。
**原因**：原书章节标题被写成普通段落，没有标题元素。
**修法**：`tidy` 识别 `^\d{2}` + 12 字以内 + 无标点的段落，转 `h2.section-title`（起新页），并补 nav/NCX 条目。
**坑**：真正的章题带 `id="filepos…"` 和内层 `span.calibre1`，必须在转换前排除，否则会破坏原有锚点、把 TOC 链接全部打空。

## 16. EPUBCheck 别急着下载

**现象**：`--install` 走 `pip download`，但机器上早就有现成 jar。
**修法**：脚本先按 `--jar` → `EPUBCHECK_JAR` → skill `tools/` → 当前目录常见位置（`*epubcheck*/epubcheck.jar`、`_ebook_research/tools/*/epubcheck/epubcheck.jar`）查找；找到就用，找不到才提示安装。

## 17. `check --compare` 的对比口径

**现象**：加了书末 `endnotes.xhtml` 后报 `差=-5163 (4.12%)`，实际一字未丢。
**原因**：旧版按**文件名**逐个配对，新文件没有同名原文件，整份注释字数被当成丢失。
**修法**：脚本已改为按**全书正文总字数**比较；报告里的差值此时只应来自 `[n]`、回链符号与注释标题。

## 18. 注释跳转断 / 标记位置偏

**现象**：正文里留着裸上标 `1`、`u`；点 `[n]` 跳不到；标记挂在章题里或隔了两段。
**原因**：原书 `sup` 自带引用位置（部分 href 已失效），早先按「上一段末尾」推断，位置与跳转都偏。
**修法**（已在 `notes` 实现）：优先用原书 `sup` 作为引用点，替换成 `[n]` 并删除旧上标；落在章题 `span.calibre1` 里的改挂段末；`tidy` 合并句子时遇到段尾 `[n]` 不跨段合并，避免标记被并进句子中间。

**补充（第四轮）**：原书正文还留着行内脚注编号（`番禺通事2`、`长尾升2`、`心甜。”I`），它们是比「上一段」更准的引用点；优先匹配编号（含 `I/z` 这类 OCR 误识，映射 1/2），其次用注释里的术语在「同页窗口」内定位。另有两个坑：`tidy` 合并段落时若把 `b.text` 接到 `b` 的子元素之后，会吞掉整段文字；CSS 覆盖层里的 `@charset`/`@namespace` 追加到既有样式表中间会被 EPUBCheck 判错，追加前应剥掉。
