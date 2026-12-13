import { readFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const PACKAGE_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

const SKILLS = [
  { name: 'books-persona', dir: 'rules' },
  { name: 'epub-kindle', dir: 'skills/epub-kindle' },
  { name: 'scan-book-ocr', dir: 'skills/scan-book-ocr' },
]

export const name = 'books-persona-skills'
export const inject = ['skills']

/** Split a leading YAML frontmatter block from a SKILL.md body. */
function parseSkill(text) {
  const match = text.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?/)
  if (!match) return { meta: {}, body: text }
  const meta = {}
  for (const line of match[1].split(/\r?\n/)) {
    const colon = line.indexOf(':')
    if (colon <= 0) continue
    const key = line.slice(0, colon).trim()
    const value = line.slice(colon + 1).trim()
    if (key && value) meta[key] = value
  }
  return { meta, body: text.slice(match[0].length) }
}

function skillFile(dir) {
  return path.join(PACKAGE_ROOT, dir, 'SKILL.md')
}

function aborted(options, control) {
  return Boolean(options?.signal?.aborted || control.signal.aborted)
}

export function apply(ctx) {
  ctx.skills.registerProvider((control) => ({
    name: 'books-persona-skills',

    async list(options = {}) {
      if (aborted(options, control)) return []
      const out = []
      for (const skill of SKILLS) {
        const file = skillFile(skill.dir)
        try {
          const { meta } = parseSkill(await readFile(file, 'utf8'))
          out.push({
            name: meta.name || skill.name,
            description: meta.description || skill.name,
            path: file,
            rank: 600,
            source: 'bundled',
            provider: 'books-persona-skills',
            invocation: { modelInvocable: true, userInvocable: true },
            locator: { dir: path.join(PACKAGE_ROOT, skill.dir) },
          })
        } catch (error) {
          console.warn(`[books-persona] skip unreadable skill ${skill.name}: ${error.message}`)
        }
      }
      return out
    },

    async get(candidate, options = {}) {
      if (aborted(options, control)) return undefined
      const dir = candidate?.locator?.dir
      if (!dir) return undefined
      const { meta, body } = parseSkill(await readFile(path.join(dir, 'SKILL.md'), 'utf8'))
      return {
        ...candidate,
        name: meta.name || candidate.name,
        description: meta.description || candidate.description,
        content: body.trimStart(),
        resourceBase: { kind: 'directory', path: dir },
      }
    },
  }))
}
