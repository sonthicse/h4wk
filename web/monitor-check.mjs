import assert from 'node:assert/strict'
import { createServer } from 'vite'

const root = new URL('.', import.meta.url).pathname
const server = await createServer({ root, cacheDir: `${root}node_modules/.vite`, configFile: `${root}vite.config.ts`, server: { middlewareMode: true }, appType: 'custom' })
try {
  const { addMonitorChannel, changeMonitorChannel, changeMonitorInterval, listMonitorChannels, getMonitorChannel, listMonitorVideos, channelQueryKey, channelDetailQueryKey, catalogQueryKey } = await server.ssrLoadModule('/src/api/monitor.ts')
  assert.deepEqual(channelQueryKey('archived', 50, 'test'), ['monitor-channels', 'archived', 50, 'test'])
  assert.deepEqual(channelDetailQueryKey('c1'), ['monitor-channel', 'c1'])
  assert.deepEqual(catalogQueryKey(null, 0), ['monitor-videos', null, 0, ''])
  const requests = []
  globalThis.fetch = async (url) => {
    requests.push(url)
    return Response.json(url.startsWith('/api/video-catalog') ? { items: [] } : { items: [], total: 0 })
  }
  assert.deepEqual(await listMonitorChannels('archived', 50, 'test'), { items: [], total: 0 })
  assert.equal(requests[0], '/api/monitor/channels?scope=archived&q=test&offset=50&limit=50')
  await getMonitorChannel('channel/1')
  assert.equal(requests[1], '/api/monitor/channels/channel%2F1')
  await listMonitorVideos('channel/1', 100)
  assert.equal(requests[2], '/api/monitor/videos?q=&offset=100&limit=50&channel_id=channel%2F1')
  await listMonitorVideos(null, 0)
  assert.equal(requests[3], '/api/monitor/videos?q=&offset=0&limit=50')
  globalThis.fetch = async () => Response.json({ detail: 'Channel unavailable' }, { status: 503 })
  await assert.rejects(getMonitorChannel('missing'), /Channel unavailable/)
  for (const action of ['archive', 'restore']) {
    globalThis.fetch = async (url, options) => {
      assert.equal(url, `/api/monitor/channels/channel%2F1/${action}`)
      assert.equal(options.method, 'POST')
      return new Response(null, { status: 204 })
    }
    assert.equal(await changeMonitorChannel('channel/1', action), undefined)
  }
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/monitor/channels/channel%2F1/schedules/comments')
    assert.equal(options.method, 'PATCH')
    assert.deepEqual(JSON.parse(options.body), { interval_seconds: 180 })
    return new Response(null, { status: 204 })
  }
  assert.equal(await changeMonitorInterval('channel/1', 'comments', 180), undefined)
  const channelId = `UC${'a'.repeat(22)}`
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/monitor/channels')
    assert.equal(options.method, 'POST')
    assert.deepEqual(JSON.parse(options.body), { url: channelId, initial_videos: 0 })
    return Response.json({ id: channelId, active: true }, { status: 201 })
  }
  assert.deepEqual(await addMonitorChannel({ url: channelId, initial_videos: 0 }), { id: channelId, active: true })
  const { collect } = await server.ssrLoadModule('/src/api/jobs.ts')
  const { default: CollectForm } = await server.ssrLoadModule('/src/components/CollectForm.tsx')
  const { createElement } = await import('react')
  const { renderToStaticMarkup } = await import('react-dom/server')
  const { QueryClient, QueryClientProvider } = await import('@tanstack/react-query')
  let collectRequests = 0
  globalThis.fetch = async (url, options) => {
    collectRequests++
    assert.equal(url, '/api/collect')
    assert.equal(options.method, 'POST')
    assert.deepEqual(JSON.parse(options.body), { url: 'h4wkDemo001', force: true })
    return Response.json([{ id: 'fixture-job' }], { status: 202 })
  }
  const markup = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(CollectForm)))
  assert.match(markup, /YouTube video or playlist link or ID/)
  assert.doesNotMatch(markup, /collect-level/)
  assert.equal(collectRequests, 0)
  assert.equal((await collect('h4wkDemo001', true))[0].id, 'fixture-job')
  console.log('Monitor API and Collect fixture checks passed')
} finally {
  await server.close()
}
