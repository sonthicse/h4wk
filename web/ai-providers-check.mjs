import assert from 'node:assert/strict'
import { createServer } from 'vite'

const root = new URL('.', import.meta.url).pathname
const server = await createServer({ root, cacheDir: `${root}node_modules/.vite`, configFile: `${root}vite.config.ts`, server: { middlewareMode: true }, appType: 'custom' })
try {
  const { getAISettings, putAISettings, testAI } = await server.ssrLoadModule('/src/api/settings.ts')
  const fixture = { providers: [
    { provider: 'onejev', enabled: true, model: 'local', endpoint: 'http://localhost:9000', images: true },
    { provider: 'jev', enabled: false, model: 'cloud', endpoint: '', images: false },
  ] }
  const result = { text: { ok: true, detail: 'ok', latency_ms: 12 }, image: { ok: false, detail: 'unavailable', latency_ms: null } }
  const requests = []
  globalThis.fetch = async (url, options) => {
    requests.push({ url, ...options })
    return Response.json(url.endsWith('/test') ? result : fixture)
  }
  assert.deepEqual(await getAISettings(), fixture)
  assert.deepEqual(await putAISettings(fixture), fixture)
  assert.deepEqual(JSON.parse(requests[1].body), fixture)
  assert.equal(requests[1].method, 'PUT')
  assert.deepEqual(await testAI('jev'), result)
  assert.equal(requests[2].url, '/api/settings/ai/jev/test')
  assert.equal(requests[2].method, 'POST')
  globalThis.fetch = async () => Response.json({ detail: 'Save rejected' }, { status: 422 })
  await assert.rejects(putAISettings(fixture), /Save rejected/)
  console.log('AI settings API fixture checks passed')
} finally {
  await server.close()
}
