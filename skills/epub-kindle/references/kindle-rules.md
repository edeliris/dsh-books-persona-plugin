# Kindle / EPUB 规则速查

> 更新：2026-12。只保留会改变制作决策的规则；版本以官方页面当前状态为准。

## 1. 版本与结构

| 项 | 现状 | 对制作的影响 |
|---|---|---|
| EPUB 3.3 | W3C REC（2026-01-13 最新） | 制作基线；3.2 出版物天然合法 |
| EPUB 3.4 | CR（未定稿） | 不作交付目标 |
| EPUBCheck | 5.4.x | 校验 EPUB 3.4 规则；`java -jar epubcheck.jar book.epub`，exit 0 = 无 error |
| nav | EPUB 3 必需目录文档（`properties="nav"`） | 必须有 `nav epub:type="toc"` |
| NCX | EPUB 3.3 已 legacy | Kindle 菜单目录仍靠它；nav + NCX 双写 |
| guide | legacy | Kindle 的“前往封面/正文”仍读它；保留 |
| 封面 | manifest `properties="cover-image"` | 缺了 Kindle 可能丢封面/缩略图 |
| 元数据 | `dc:title/identifier/language` + `dcterms:modified` | `modified` 是 EPUB 3 必需 |

官方：[EPUB 3.3](https://www.w3.org/TR/epub-33/)｜[EPUBCheck](https://github.com/w3c/epubcheck)

## 2. Kindle 格式链

| 路径 | 结果 | ET | 适用 |
|---|---|---|---|
| Send to Kindle（EPUB） | Amazon 转 KFX | 有 | 自读首选，单文件 ≤200 MB |
| Calibre → AZW3 | KF8 | 无 | 离线、可控，USB 侧载 |
| KFX Output + Kindle Previewer | KFX | 有 | 要断词/连字/Page Flip |

- Kindle 不直接读 EPUB；USB 塞 EPUB 无效。
- KF8 支持的 HTML/CSS 是子集；ET 另有一套标签表。
- 中文 KDP：只列繁体中文 Beta，且只收 DOC/DOCX、必须横排；**简体中文电子书无官方 KDP 路径**。
- 官方：[KF8 支持表](https://kdp.amazon.com/en_US/help/topic/GG5R7N649LECKP7U)｜[ET 支持表](https://kdp.amazon.com/en_US/help/topic/GB5GDY7WAJDN9GFK)｜[Send to Kindle](https://www.amazon.com/gp/help/customer/display.html?nodeId=G5WYD9SAF7PGXRNA)｜[中文繁体 Beta](https://kdp.amazon.com/en_US/help/topic/G27T64E65VM6JWKK)｜[Previewer 4](https://www.kdpcommunity.com/s/article/Kindle-Previewer-4-now-available-for-download?language=en_US)

## 3. 排版基线（中文流式书）

| 部位 | 写法 | 备注 |
|---|---|---|
| 正文 | `font-size:1em; line-height:1.6; text-align:justify` | 行距 clreq 建议 1.5～2.0 |
| 段落 | `margin:0; text-indent:2em` | 标题后/引文后首段不缩进 |
| 标题 | `h1 1.6em / h2 1.4em`，居中，`page-break-after:avoid` | 一章一个 XHTML 更稳 |
| 图片 | `max-width:100%; height:auto` | 全页图 ≥1200×1800；正文图长边 ≤1920 |
| 脚注 | `aside[epub|type~="footnote"]` + `a[epub|type="noteref"]` | 必须双向链接 |
| 避免 | px/pt 字号、伪元素关键版面、`position:fixed`、复杂 float/flex/grid、`@page` | Kindle 用户会覆盖字体/字号/行距/对齐 |

- 正文不要指定 `font-family`；要内嵌只用 TTF/OTF，子集化，保留授权。
- Kindle 的 Aa 菜单可改字体/字号/粗细/行距/段距/字距/页边距/对齐；书内嵌字体只多一个“Publisher font”。
- 中文标点：省略号 `……`、破折号 `——`、弯引号、书名号；不要用 U+3000 伪造缩进。
- 参考：[W3C clreq](https://www.w3.org/TR/clreq/)｜[Standard Ebooks Manual 1.9.1](https://standardebooks.org/manual/1.9.1)

## 4. 封面 / 目录 / 注释 / 页码

- **封面**：KDP 营销封面建议 1600×2560、比例 ≥1.6:1；EPUB 内还要一张内嵌封面，并带 `cover-image` 语义。side-load 新机型的缩略图依赖封面缓存，Send to Kindle 更稳。
- **目录**：Kindle 菜单目录来自 NCX；HTML 目录页建议放书前部；**层级 ≤2**；条目必须可点，死链是 KDP 明示的质量问题；目录里不要写页码。
- **注释**：Amazon 强制“正文→注释、注释→正文”双向链接；EPUB 3 用 `noteref` + `aside footnote` 可在部分设备弹窗；非注释的内部链接不要做双向，避免误触发弹窗。
- **页码**：EPUB 3 的 `page-list` 可选；没有纸书映射就不要造页码，目录/索引里也不要写死页码。
- **图片**：JPEG/PNG；300 PPI；不要用图片代替文字；表格建议 ≤5 列×50 行。
- **Look Inside**：试读是书稿前 10%，版权页/长目录会挤掉正文。
- 官方：[封面规范](https://kdp.amazon.com/en_US/help/topic/G200645690)｜[目录指南](https://kdp.amazon.com/en_US/help/topic/GY3AD8C6C6GAG42N)｜[脚注/链接](https://kdp.amazon.com/en_US/help/topic/GQ6JQ7FM6C72HE4X)

## 5. 交付前检查

1. EPUBCheck 5.4：0 error / 0 warning。
2. `mimetype` 第一项、不压缩。
3. nav + NCX 都有；封面有 `cover-image`；`dcterms:modified` 存在。
4. 注释 `refs == 锚点`；回链 0 错。
5. 正文字数差 ≈ `[n]` 标记数。
6. 图片：无未列 manifest 文件；无 0 字节；扩展名与 media-type 一致。
7. Kindle Previewer / 真机：封面、目录、注释往返、图片、字号切换。

## 6. 常见结论（避免重复调研）

- Sigil 无 CLI/无 headless；批量用代码，不指望 GUI 自动化。
- Calibre `ebook-polish --cleanup` 需 9.20+；9.17 无此参数。
- EPUBCheck 可从 PyPI `epubcheck` wheel 安装，不需要 GitHub。
- 中文竖排在 Kindle 上不可靠；KDP 繁体要求横排。
- KEPUB/kepubify 是 Kobo，不是 Kindle。
