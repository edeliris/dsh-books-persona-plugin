import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const pkg = JSON.parse(await readFile(path.join(root, 'package.json'), 'utf8'))
const outDir = path.join(root, 'docs')
const useGit = process.env.MARKET_SOURCE === 'git'
const commit = useGit
  ? (process.env.MARKET_COMMIT
    || execFileSync('git', ['rev-parse', 'HEAD'], { cwd: root, encoding: 'utf8' }).trim())
  : null
const source = useGit
  ? {
      type: 'git',
      url: 'https://github.com/edeliris/dsh-books-persona-plugin',
      commit,
    }
  : { type: 'npm' }

const index = {
  format: 1,
  title: { en: 'Books persona plugins', zh: '电子书精排插件' },
  plugins: [
    {
      name: pkg.name,
      title: { en: 'Books persona', zh: 'Books 电子书精排' },
      description: {
        en: pkg.description,
        zh: '中文电子书精排与扫描书 OCR：EPUB 修复、注释归并、EPUB 3 重建、校验与 AZW3。',
      },
      icon: 'icons/books.svg',
      author: pkg.author,
      homepage: pkg.homepage,
      repository: { url: 'https://github.com/edeliris/dsh-books-persona-plugin' },
      versions: [
        {
          version: pkg.version,
          publishTimestamp: Math.floor(Date.now() / 1000),
          source,
          engines: { dsh: pkg.engines.dsh },
        },
      ],
    },
  ],
}

await mkdir(outDir, { recursive: true })
const out = path.join(outDir, 'index.json')
await writeFile(out, `${JSON.stringify(index, null, 2)}\n`, 'utf8')
console.log(`wrote ${out} (${pkg.name}@${pkg.version})`)
