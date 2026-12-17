import assert from 'node:assert/strict'
import { createServer } from 'vite'

const root = new URL('.', import.meta.url).pathname
const server = await createServer({ root, cacheDir: `${root}node_modules/.vite`, configFile: `${root}vite.config.ts`, server: { middlewareMode: true }, appType: 'custom' })
try {
  const { getVideoCatalog } = await server.ssrLoadModule('/src/api/videos.ts')
  const fixture = { video: { id: 'test/id', title: 'Test', channel_id: null, published_at: null, current_run_id: null, version: 1 }, captures: [], runs: [] }
  globalThis.fetch = async (url) => {
    assert.equal(url, '/api/video-catalog/test%2Fid?capture_offset=50&run_offset=100&limit=50')
    return Response.json(fixture)
  }
  assert.deepEqual(await getVideoCatalog('test/id', 50, 100), fixture)
  globalThis.fetch = async () => Response.json({ detail: 'Not found' }, { status: 404 })
  assert.equal(await getVideoCatalog('test/id', 0, 0), null)
  globalThis.fetch = async () => Response.json({ detail: 'Unavailable' }, { status: 500 })
  await assert.rejects(getVideoCatalog('test/id', 0, 0), /Unavailable/)
  console.log('Video catalog fixture checks passed')
} finally {
  await server.close()
}
