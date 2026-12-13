# dsh-books-persona

DeepSeek Harness 的 **Books** 预设插件：中文电子书精排（EPUB → Kindle）与扫描书 OCR 流水线。

安装后会在预设列表里增加一个 **Books**，并注册三个技能：

| 技能 | 用途 |
|---|---|
| `books-persona` | 电子书规则：输入分流、修复顺序、验收标准、环境要求 |
| `epub-kindle` | 已有 EPUB 的体检、注释归并、EPUB 3 重建、中文排版、校验、转 AZW3 |
| `scan-book-ocr` | 扫描 PDF 的 OCR、页序重建、逐章视觉校对、合书 |

## 安装

要求 DSH `>=0.3.0-rc.1 <0.4.0`。

```sh
dsh plugin --profile <profile> add dsh-books-persona
```

npm 尚未发布时，可直接从 git 安装：

```sh
dsh plugin --profile <profile> add git+https://github.com/edeliris/dsh-books-persona-plugin.git
```

或从 tarball 安装：

```sh
npm pack
dsh plugin --profile <profile> add ./dsh-books-persona-0.1.0.tgz
```

安装后重启 DSH，在预设里选 **Books**。如果你本地已经有一个 `preset-books` 行，先移除或改名，否则本地 patch 会覆盖插件里的预设。

发布前先登录 npm，并确认目标是官方 registry（本包已用 `publishConfig` 固定为 npmjs）：

```sh
npm login
npm publish
```

## 依赖

- Python 3.10+：`lxml`、`Pillow`；扫描书另需 `PyMuPDF`。
- EPUBCheck：脚本自动探测；没有时可用 `epubcheck --install`。
- Calibre：`ebook-convert` 在 `PATH`，或设 `EBOOK_CONVERT`；仅 `kindle` 子命令需要。
- 扫描书的 PP-OCRv6 / MiniCPM 由 `pdf` / `minicpm-ocr` skill 提供，本插件不包含 token。

## 市场索引

`docs/index.json` 是可直接托管的插件索引，`docs/icons/books.svg` 是图标。

在源码仓库里运行 `npm run market`，会按 `package.json` 重新生成索引。

- 默认生成 npm 源。
- `MARKET_SOURCE=git npm run market` 生成指向当前 `HEAD` 提交的 git 源；npm 发布前也能直接安装。

把 `docs/` 放到任意 HTTPS 静态主机（GitHub Pages、对象存储等），在 DSH 的 **插件 → 发现 → 添加索引源** 填入 `index.json` 的 URL。GitHub Pages 的源目录选 `/docs` 即可。

本仓库的索引地址：

```
https://edeliris.github.io/dsh-books-persona-plugin/index.json
```

## 许可

MIT。插件只包含工具与规则，不包含任何书籍正文。
