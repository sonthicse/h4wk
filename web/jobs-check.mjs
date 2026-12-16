import assert from 'node:assert/strict'
import { createServer } from 'vite'

const root = new URL('.', import.meta.url).pathname
const server = await createServer({ root, cacheDir: `${root}node_modules/.vite`, configFile: `${root}vite.config.ts`, server: { middlewareMode: true }, appType: 'custom' })
try {
  const { listJobsPage, getJob } = await server.ssrLoadModule('/src/api/jobs.ts')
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
  console.log('Jobs API fixture checks passed')
} finally {
  await server.close()
}
