import assert from 'node:assert/strict'
import { createServer } from 'vite'

const root = new URL('.', import.meta.url).pathname
const server = await createServer({ root, cacheDir: `${root}node_modules/.vite`, configFile: `${root}vite.config.ts`, server: { middlewareMode: true }, appType: 'custom' })
try {
  const { listJobsPage, getJob, getJobEvents } = await server.ssrLoadModule('/src/api/jobs.ts')
  const requests = []
  globalThis.fetch = async (url) => {
    requests.push(url)
    return Response.json(url.includes('/page?') ? { items: [], total: 0 } : { id: 'job/1' })
  }
  assert.deepEqual(await listJobsPage('history', 50), { items: [], total: 0 })
  assert.equal(requests[0], '/api/jobs/page?scope=history&offset=50&limit=50')
  assert.deepEqual(await getJob('job/1'), { id: 'job/1' })
  assert.equal(requests[1], '/api/jobs/job%2F1')
  globalThis.fetch = async () => Response.json({ detail: 'Job missing' }, { status: 404 })
  await assert.rejects(getJob('missing'), /Job missing/)
  const { signal } = new AbortController()
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/jobs/job%2F1/events?view=errors&before_id=42')
    assert.equal(options.signal, signal)
    return Response.json({ items: [], next_before_id: null })
  }
  assert.deepEqual(await getJobEvents('job/1', 'errors', 42, signal), { items: [], next_before_id: null })
  console.log('Jobs API fixture checks passed')
} finally {
  await server.close()
}
