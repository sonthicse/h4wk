import { CountingNumber } from '@animate-ui/react/primitives/texts/counting-number'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, BellRing, Clapperboard, Film, Layers, ListChecks, Radio, Volume2, VolumeX, type LucideIcon } from 'lucide-react'
import { Link } from 'react-router'
import { getAlertDashboard, getDashboard, type DashboardStats } from '@/api/dashboard'
import { listAlerts } from '@/api/alerts'
import { useRef, useState } from 'react'
import { getMonitorCommentQueue } from '@/api/monitor'
import { getAISettings, getSourcesSettings, sourceLabel } from '@/api/settings'
import ActivityChart from '@/components/dashboard/ActivityChart'
import Donut, { type DonutSlice } from '@/components/dashboard/Donut'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'

function StatCard({ label, value, to, icon: Icon }: { label: string; value?: number; to: string; icon: LucideIcon }) {
  return <Link to={to} className="block rounded-xl focus-visible:ring-3 focus-visible:ring-ring/50">
    <Card className="h-full hover:bg-muted/40"><CardHeader>
      <div className="flex justify-between gap-2"><CardDescription>{label}</CardDescription><Icon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" /></div>
      <CardTitle className="text-3xl tabular-nums">{value == null ? '—' : <CountingNumber number={value} />}</CardTitle>
    </CardHeader></Card>
  </Link>
}

function FeaturedVideo({ video }: { video: DashboardStats['featured_video'] }) {
  const player = useRef<HTMLVideoElement>(null)
  const [muted, setMuted] = useState(true)
  const [failed, setFailed] = useState(false)
  const playable = video?.media_url && !failed
  const seconds = Math.floor(video?.duration_s ?? 0)
  const duration = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
  return <Card className="min-w-0">
    <CardHeader><CardTitle>Featured video</CardTitle></CardHeader>
    <CardContent>{video ? <div className="space-y-2">
      <div className="relative grid aspect-video w-full place-items-center overflow-hidden rounded-md bg-muted">
        {playable ? <video ref={player} src={video.media_url ?? undefined} poster={video.preview_url ?? undefined} autoPlay loop muted={muted} playsInline disablePictureInPicture disableRemotePlayback tabIndex={-1} className="pointer-events-none absolute inset-0 size-full object-contain" onLoadedMetadata={event => {
          void event.currentTarget.play().catch(() => { /* Nút âm thanh thử phát lại khi người dùng bấm. */ })
        }} onError={() => setFailed(true)} /> : video.preview_url ? <img src={video.preview_url} alt="" className="absolute inset-0 size-full object-contain" /> : <Film aria-hidden="true" className="text-muted-foreground" />}
        {playable && <Button type="button" size="icon-sm" className="absolute bottom-2 left-2" aria-label={muted ? 'Unmute featured video' : 'Mute featured video'} onClick={() => {
          if (!player.current) return
          player.current.muted = !player.current.muted
          setMuted(player.current.muted)
          void player.current.play().catch(() => { /* Trình duyệt có thể chặn phát. */ })
        }}>{muted ? <VolumeX /> : <Volume2 />}</Button>}
        {video.duration_s != null && <Badge className="absolute right-2 bottom-2">{duration}</Badge>}
      </div>
      {!playable && <p className="text-xs text-muted-foreground">{failed ? 'The saved video cannot be played in this browser.' : 'No saved video available.'}</p>}
      <Link to={`/videos/${encodeURIComponent(video.id)}`} className="block rounded-md focus-visible:ring-3 focus-visible:ring-ring/50">
      <div className="flex items-center justify-between gap-3"><div className="min-w-0">
        <p className="break-words font-semibold">{video.title}</p>
        <p className="text-sm text-muted-foreground">{video.channel && `${video.channel} · `}{video.finding_count} findings</p>
      </div><ArrowRight aria-hidden="true" className="size-4 shrink-0" /></div>
      </Link>
    </div> : <p className="text-sm text-muted-foreground">No videos collected yet.</p>}</CardContent>
  </Card>
}

const videoLabels = { with_alert: 'With alert', no_findings: 'No findings', incomplete: 'Incomplete', not_analyzed: 'Not analyzed' }
const alertLabels = { pending: 'Pending', confirmed: 'Confirmed', false_positive: 'False positive', needs_evidence: 'Needs evidence' }
const coverageLabels = { timeline: 'Transcript timeline', speech_to_text: 'Speech-to-text', ocr: 'OCR' }

function StatusCard({ title, labels, counts, alerts = false }: {
  title: string; labels: Record<string, string>; counts?: Record<string, number>; alerts?: boolean
}) {
  const slices: DonutSlice[] = Object.entries(labels).map(([key, label], index) => ({
    key, label, value: counts?.[key] ?? 0, color: `var(--dashboard-series-${index + 1})`,
  }))
  const total = slices.reduce((sum, slice) => sum + slice.value, 0)
  return <Card className="min-w-0">
    <CardHeader><CardTitle>{title}</CardTitle><CardDescription>{counts ? `${total} total` : 'Counts unavailable'}</CardDescription></CardHeader>
    {counts && <CardContent className="space-y-4">
      <div className="flex justify-center"><Donut slices={slices} centerLabel={alerts ? 'alerts' : 'videos'} /></div>
      <table className="w-full text-sm"><caption className="sr-only">{title} breakdown</caption><tbody>
        {slices.map(({ key, label, value, color }) => <tr key={key}>
          <th scope="row" className="py-1 text-left font-medium"><span aria-hidden="true" className="me-2 inline-block size-2 rounded-sm" style={{ backgroundColor: color }} />{alerts ? <Link className="rounded-sm hover:text-primary focus-visible:ring-2" to={`/alerts?status=${key}`}>{label}</Link> : label}</th>
          <td className="text-right tabular-nums text-muted-foreground">{total ? Math.round(value / total * 100) : 0}%</td>
          <td className="w-10 text-right tabular-nums">{value}</td>
        </tr>)}
      </tbody></table>
    </CardContent>}
  </Card>
}

export default function DashboardPage() {
  const stats = useQuery({ queryKey: ['dashboard'], queryFn: getDashboard, refetchInterval: 5000 })
  const alerts = useQuery({ queryKey: ['dashboard', 'alerts'], queryFn: getAlertDashboard, refetchInterval: 5000 })
  const recent = useQuery({ queryKey: ['alerts', 'dashboard-recent'], queryFn: () => listAlerts({ q: '', status: '', severity: '', offset: 0, sort: 'recent', limit: 3 }), refetchInterval: 15000 })
  const queue = useQuery({ queryKey: ['monitor-comment-queue'], queryFn: getMonitorCommentQueue, refetchInterval: 15000 })
  const sources = useQuery({ queryKey: ['dashboard', 'sources'], queryFn: getSourcesSettings, refetchInterval: 15000 })
  const ai = useQuery({ queryKey: ['dashboard', 'ai'], queryFn: getAISettings, refetchInterval: 15000 })

  if (stats.isPending) return <div className="space-y-4"><Skeleton className="h-28" /><Skeleton className="h-64" /></div>
  if (!stats.data) return <Alert variant="destructive"><AlertTitle>Could not load the dashboard</AlertTitle><AlertDescription>Try reloading the page.</AlertDescription></Alert>
  const d = stats.data

  return <div className="dashboard space-y-4">
    <div className="flex justify-end"><Link to="/alerts" className={buttonVariants({ size: 'sm' })}>View alerts <ArrowRight aria-hidden="true" /></Link></div>
    {(stats.isError || alerts.isError) && <Alert variant="destructive"><AlertTitle>Could not refresh all dashboard counts</AlertTitle><AlertDescription>Showing the last available data.</AlertDescription></Alert>}
    <section aria-label="Workspace totals" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <StatCard icon={Radio} label="Channels" value={d.channel_count} to="/monitor" />
      <StatCard icon={Clapperboard} label="Videos" value={d.video_count} to="/monitor" />
      <StatCard icon={BellRing} label="Pending alerts" value={alerts.data?.pending} to="/alerts?status=pending" />
      <StatCard icon={ListChecks} label="Running jobs" value={d.running_jobs} to="/jobs?scope=active" />
    </section>
    <section aria-label="Video and alert summary" className="grid items-stretch gap-3 lg:grid-cols-3">
      <FeaturedVideo key={d.featured_video?.media_url ?? d.featured_video?.id} video={d.featured_video} />
      <StatusCard title="Video status" labels={videoLabels} counts={d.video_status} />
      <StatusCard title="Alert status" labels={alertLabels} counts={alerts.data?.by_status} alerts />
    </section>
    <section aria-label="Processing summary" className="grid items-stretch gap-3 lg:grid-cols-3">
      <ActivityChart data={d.activity} />
      <Card className="min-w-0"><CardHeader><CardTitle>Analysis coverage</CardTitle><CardDescription>Saved outputs from applied analyses · {d.video_count} videos</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          {Object.entries(coverageLabels).map(([key, label]) => <div key={key}>
            <div className="flex justify-between gap-2 text-sm"><span>{label}</span><span className="tabular-nums text-muted-foreground">{d.coverage[key]} / {d.video_count}</span></div>
            <meter aria-label={label} min={0} max={Math.max(1, d.video_count)} value={d.coverage[key]} className="block h-2 w-full" />
          </div>)}
        </CardContent>
      </Card>
      <Card className="min-w-0"><CardHeader><CardTitle>Recent alerts</CardTitle></CardHeader><CardContent className="space-y-2 text-sm">
        {recent.isError && <p role="alert">Could not refresh alerts.</p>}
        {recent.isPending && <p role="status">Loading alerts…</p>}
        {recent.data?.items.length === 0 && <p>No alerts yet.</p>}
        <ul className="space-y-2">{recent.data?.items.map(alert => <li key={alert.video_id} className="flex items-start justify-between gap-2">
          <Link className="min-w-0 truncate underline" title={alert.title || alert.video_id} to={`/alerts?${new URLSearchParams({ selected: alert.video_id })}`}>{alert.title || alert.video_id}</Link>
          <Badge variant="outline">{alertLabels[alert.status]}</Badge>
        </li>)}</ul>
      </CardContent></Card>
    </section>
    <Card><CardContent className="flex flex-wrap items-center gap-2">
      <CardTitle className="me-auto flex items-center gap-2"><Layers aria-hidden="true" className="size-4" />Provider status</CardTitle>
      {(sources.isPending || ai.isPending) && <p role="status">Loading providers…</p>}
      {(sources.isError || ai.isError || queue.isError) && <p role="alert">Some provider information is unavailable.</p>}
      {sources.data?.sources.filter(source => source.implemented).map(source => <Badge key={source.name} variant="outline">{sourceLabel[source.name]} · {source.enabled ? source.status === 'paused' ? 'Paused' : 'Enabled' : 'Disabled'}</Badge>)}
      {ai.data?.providers.map(provider => <Badge key={provider.provider} variant="outline">{provider.provider === 'onejev' ? 'OneJev' : 'Jev'} · {provider.enabled ? 'Enabled' : 'Disabled'}</Badge>)}
      {queue.data && <Link to="/monitor" className="text-sm underline">{queue.data.pending} comments pending{queue.data.provider_state === 'paused' && ' · AI paused'}</Link>}
    </CardContent></Card>
  </div>
}
