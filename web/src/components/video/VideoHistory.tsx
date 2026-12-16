import { useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router'
import { getVideoCatalog } from '@/api/videos'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

const limit = 50
export const historyOffset = (value: string | null) => {
  const n = Number(value)
  return Number.isSafeInteger(n) && n >= 0 ? n : 0
}

export function useVideoHistory(videoId: string, captureOffset: number, runOffset: number) {
  return useQuery({
    queryKey: ['video-catalog', videoId, captureOffset, runOffset],
    queryFn: () => getVideoCatalog(videoId, captureOffset, runOffset),
    placeholderData: (previous, query) => query?.queryKey[1] === videoId ? previous : undefined,
  })
}

export default function VideoHistory({ catalog }: { catalog: ReturnType<typeof useVideoHistory> }) {
  const [params, setParams] = useSearchParams()
  const captureOffset = historyOffset(params.get('capture_offset'))
  const runOffset = historyOffset(params.get('run_offset'))
  const page = (key: string, value: number) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, String(value)); else next.delete(key)
    setParams(next)
  }
  if (catalog.isPending) return <p>Loading history…</p>
  if (!catalog.data && !catalog.isError) return null
  return <Card>
    <CardHeader><CardTitle>Capture and run history</CardTitle><CardDescription>Run evidence is not available here.</CardDescription></CardHeader>
    <CardContent className="space-y-4">
      {catalog.isError && <p role="alert" className="text-sm text-destructive">Could not load video history.{catalog.data ? ' Showing the last available data.' : ''}</p>}
      {catalog.data && <>
        {catalog.isFetching && <p className="text-sm text-muted-foreground">Refreshing history…</p>}
        <section className="space-y-2"><h3 className="font-semibold">Captures</h3>
          {catalog.data.captures.length === 0 && <p className="text-sm">No captures on this page.</p>}
          <ul className="space-y-1">{catalog.data.captures.map(({ capture }) => <li key={capture} className="break-all text-sm">{capture}</li>)}</ul>
          <div className="flex gap-2"><Button size="sm" variant="outline" disabled={!captureOffset || catalog.isPlaceholderData} onClick={() => page('capture_offset', Math.max(0, captureOffset - limit))}>Previous captures</Button><Button size="sm" variant="outline" disabled={catalog.data.captures.length < limit || catalog.isPlaceholderData} onClick={() => page('capture_offset', captureOffset + limit)}>Next captures</Button></div>
        </section>
        <section className="space-y-2"><h3 className="font-semibold">Runs</h3>
          {catalog.data.runs.length === 0 && <p className="text-sm">No runs on this page.</p>}
          <ul className="space-y-2">{catalog.data.runs.map((run) => <li key={run.id} className="break-words rounded-md border p-3 text-sm"><p className="break-all font-medium">{run.id}{run.id === catalog.data?.video.current_run_id && ' · Current'}</p><p>Status: {run.status} · Capture: {run.capture}</p><p>Model: {run.model} · Question: {run.question}</p></li>)}</ul>
          <div className="flex gap-2"><Button size="sm" variant="outline" disabled={!runOffset || catalog.isPlaceholderData} onClick={() => page('run_offset', Math.max(0, runOffset - limit))}>Previous runs</Button><Button size="sm" variant="outline" disabled={catalog.data.runs.length < limit || catalog.isPlaceholderData} onClick={() => page('run_offset', runOffset + limit)}>Next runs</Button></div>
        </section>
      </>}
    </CardContent>
  </Card>
}
