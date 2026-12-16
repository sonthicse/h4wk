import assert from 'node:assert/strict'
import { createServer } from 'vite'

const root = new URL('.', import.meta.url).pathname
const server = await createServer({ root, cacheDir: `${root}node_modules/.vite`, configFile: `${root}vite.config.ts`, server: { middlewareMode: true }, appType: 'custom' })
try {
  const { getAlertDashboard } = await server.ssrLoadModule('/src/api/dashboard.ts')
  const fixture = { pending: 2, by_severity: { low: 0, medium: 1, high: 0, critical: 1 } }
  globalThis.fetch = async (url) => {
    assert.equal(url, '/api/dashboard/alerts')
    return Response.json(fixture)
  }
  assert.deepEqual(await getAlertDashboard(), fixture)
  globalThis.fetch = async () => Response.json({ detail: 'Unavailable' }, { status: 500 })
  await assert.rejects(getAlertDashboard(), /Unavailable/)
  console.log('Dashboard alert API fixture checks passed')
} finally {
  await server.close()
}
