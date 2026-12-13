import { apply } from '../lib/skills.js'

const providers = []
const ctx = {
  skills: {
    registerProvider(create) {
      providers.push(create({ signal: new AbortController().signal, invalidate() {} }))
    },
  },
}

apply(ctx)
if (providers.length !== 1) throw new Error(`expected 1 provider, got ${providers.length}`)
const provider = providers[0]
const list = await provider.list({})
console.log('skills:', list.map((s) => `${s.name}(${s.rank})`).join(', '))
for (const candidate of list) {
  const def = await provider.get(candidate, {})
  if (!def || !def.content) throw new Error(`empty skill: ${candidate.name}`)
  console.log(`${candidate.name}: content=${def.content.length} base=${def.resourceBase?.path}`)
}
