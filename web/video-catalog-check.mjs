import assert from 'node:assert/strict'
import { createServer } from 'vite'

const root = new URL('.', import.meta.url).pathname
const server = await createServer({ root, cacheDir: `${root}node_modules/.vite`, configFile: `${root}vite.config.ts`, server: { middlewareMode: true }, appType: 'custom' })
try {
  const { applyCatalogRun, compareCatalogRun, discardCatalogRun, getCatalogRun, getSavedMedia, getVideoCatalog, listTranscripts, mediaUrl, reanalyzeCapture, runImageUrl, runMediaUrl } = await server.ssrLoadModule('/src/api/videos.ts')
  const playbackCapture = '20250101T000000'
  const capturePath = `/api/videos/test%2Fid/media?capture=${playbackCapture}`
  assert.equal(mediaUrl('test/id', playbackCapture), capturePath)
  globalThis.fetch = async (url) => {
    assert.equal(url, capturePath.replace('/media?', '/transcripts?'))
    return Response.json([])
  }
  assert.deepEqual(await listTranscripts('test/id', playbackCapture), [])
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
  const draft = { run: { id: 'r_draft', status: 'draft' }, analysis: { run_id: 'r_draft' } }
  const { signal } = new AbortController()
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/video-catalog/test%2Fid/runs/r_draft')
    assert.equal(options.signal, signal)
    return Response.json(draft)
  }
  assert.deepEqual(await getCatalogRun('test/id', 'r_draft', signal), draft)
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/video-catalog/test%2Fid/media-evidence')
    assert.equal(options.signal, signal)
    return Response.json(null)
  }
  assert.equal(await getSavedMedia('test/id', signal), null)
  globalThis.fetch = async () => Response.json({ detail: 'Run evidence is unavailable' }, { status: 409 })
  await assert.rejects(getCatalogRun('test/id', 'r_draft'), /Run evidence is unavailable/)
  assert.equal(runMediaUrl('test/id', 'r_two'), '/api/video-catalog/test%2Fid/runs/r_two/media')
  assert.equal(runImageUrl('test/id', 'r_one', 'frame:frames/01.jpg'), '/api/video-catalog/test%2Fid/runs/r_one/image?evidence_id=frame%3Aframes%2F01.jpg')
  globalThis.fetch = async (url, options) => {
    assert.equal(options.method, 'POST')
    if (url === '/api/video-catalog/test%2Fid/runs/r_one/apply') {
      assert.deepEqual(JSON.parse(options.body), { expected_version: 3 })
      return Response.json({ detail: 'Video changed' }, { status: 409 })
    }
    assert.equal(url, '/api/video-catalog/test%2Fid/runs/r_two/discard')
    assert.equal(options.body, undefined)
    return new Response(null, { status: 204 })
  }
  await assert.rejects(applyCatalogRun('test/id', 'r_one', 3), /Video changed/)
  assert.equal(await discardCatalogRun('test/id', 'r_two'), undefined)
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/video-catalog/test%2Fid/captures/20250101T000000/reanalyze')
    assert.equal(options.method, 'POST')
    assert.equal(options.body, undefined)
    return Response.json({ id: 'j_next', status: 'queued' }, { status: 202 })
  }
  assert.equal((await reanalyzeCapture('test/id', '20250101T000000')).id, 'j_next')
  const comparison = { current: null, draft, changes: [], unchanged: 0 }
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/video-catalog/test%2Fid/runs/r_draft/comparison')
    assert.equal(options.signal, signal)
    return Response.json(comparison)
  }
  assert.deepEqual(await compareCatalogRun('test/id', 'r_draft', signal), comparison)
  console.log('Video catalog fixture checks passed')
} finally {
  await server.close()
}
