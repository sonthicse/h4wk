import { useQuery } from '@tanstack/react-query'
import { ExternalLink } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { listEntities } from '@/api/entities'
import { listQueue, type QueueItem } from '@/api/review'
import {
  getTimeline,
  getVideo,
  listComments,
  listTranscripts,
  mediaUrl,
  toVideoFinding,
  type VideoDetail,
  type VideoFinding,
} from '@/api/videos'
import ReanalyzeButton from '@/components/ReanalyzeButton'
import CapturesTab from '@/components/video/CapturesTab'
import VideoHistory, { historyOffset, useVideoHistory } from '@/components/video/VideoHistory'
import CommentsTab from '@/components/video/CommentsTab'
import FindingTimeline from '@/components/video/FindingTimeline'
import KeyframeStrip from '@/components/video/KeyframeStrip'
import { buildKeyframes } from '@/components/video/keyframes'
import EvidencePanel from '@/components/video/EvidencePanel'
import VerdictCard from '@/components/video/VerdictCard'
import Player from '@/components/video/Player'
import TranscriptPane from '@/components/video/TranscriptPane'
import { usePlayer } from '@/components/video/usePlayer'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { formatVnDateTime } from '@/lib/format'
import { timedSources } from '@/lib/findings'

const LEAD_S = 2

type Tab = 'comments' | 'captures'

const count = (n: number | null | undefined) => (n == null ? '—' : n.toLocaleString('en-GB'))

function VideoView({
  detail,
  findings,
  items,
  finding,
  t,
  catalog,
}: {
  catalog: ReturnType<typeof useVideoHistory>
  detail: VideoDetail
  items: QueueItem[]
  findings: VideoFinding[]
  finding: VideoFinding | null
  t: number | null
}) {
  const { video, channel, captures } = detail
  const [, setSearchParams] = useSearchParams()
  const [tab, setTab] = useState<Tab>('comments')

  const hasMedia = captures.some((c) => c.has_media)

  const timeline = useQuery({ queryKey: ['timeline', video.id], queryFn: () => getTimeline(video.id) })
  const transcripts = useQuery({
    queryKey: ['transcripts', video.id],
    queryFn: () => listTranscripts(video.id),
  })
  const comments = useQuery({
    queryKey: ['comments', video.id],
    queryFn: () => listComments(video.id),
  })
  const entities = useQuery({ queryKey: ['entities'], queryFn: listEntities })

  const entityNames = useMemo(() => Object.fromEntries((entities.data ?? []).map((e) => [e.id, e.name])), [entities.data])
  const keyframes = useMemo(() => buildKeyframes(timeline.data, findings, entityNames), [timeline.data, findings, entityNames])
  const findingByComment = useMemo(
    () => new Map(findings.flatMap((f) => (f.commentId ? [[f.commentId, f.id] as const] : []))),
    [findings],
  )
  const commentList = comments.data ?? []

  const durationHint =
    video.duration_s ??
    Math.max(0, ...(timeline.data?.segments ?? []).map((s) => s.end), ...findings.map((f) => f.end ?? 0))

  const startAt = t ?? (finding && timedSources.has(finding.sourceKind) && finding.start !== null ? finding.start - LEAD_S : null)
  const hasTarget = startAt !== null
  const { controls: player, videoProps, failed } = usePlayer(durationHint, Math.max(startAt ?? 0, 0), hasTarget)

  const ownHref = `/videos/${video.id}`
  const findingHref = (id: string) => {
    const next = new URLSearchParams(window.location.search)
    next.set('finding', id)
    next.delete('t')
    return `${ownHref}?${next}`
  }

  const openFinding = (f: VideoFinding, at?: number) =>
    setSearchParams((previous) => {
      const next = new URLSearchParams(previous)
      next.set('finding', f.id)
      if (at === undefined) next.delete('t'); else next.set('t', String(Math.max(0, at - LEAD_S)))
      return next
    })

  const openEvidence = (it: QueueItem) => {
    const vf = toVideoFinding(it)
    if (vf.sourceKind === 'comment') setTab('comments')
    openFinding(vf, timedSources.has(vf.sourceKind) && vf.start !== null ? vf.start : undefined)
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-col items-start justify-between gap-4 md:flex-row">
        <div className="space-y-1">
          <h1 className="text-2xl font-semibold">{video.title}</h1>
          <p className="text-sm text-muted-foreground">
            {channel?.title ?? video.channel_id}
            {video.published_at && <> · published {formatVnDateTime(video.published_at)}</>}
          </p>
        </div>
        <div className="flex flex-wrap justify-end gap-2 text-sm">
          {video.view_count != null && <Badge variant="outline">{count(video.view_count)} views</Badge>}
          {video.like_count != null && <Badge variant="outline">{count(video.like_count)} likes</Badge>}
          {video.comment_count != null && <Badge variant="outline">{count(video.comment_count)} comments</Badge>}
          <Badge variant={findings.length > 0 ? 'destructive' : 'outline'}>{findings.length} findings</Badge>
          <ReanalyzeButton videoIds={[video.id]} label="Re-analyze" />
          <a
            href={`https://www.youtube.com/watch?v=${encodeURIComponent(video.id)}`}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-primary hover:underline"
          >
            YouTube <ExternalLink className="size-3.5" />
          </a>
        </div>
      </div>

      <VerdictCard videoId={video.id} />

      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_24rem] items-start gap-6">
        <div className="min-w-0 space-y-6">
          <div className="max-w-3xl">
            <Player
              player={player}
              videoProps={videoProps}
              src={hasMedia ? mediaUrl(video.id) : null}
              failed={failed}
              activeFinding={finding}
              videoId={video.id}
              capture={timeline.data?.capture}
              keyframes={keyframes}
              findings={findings}
            />
          </div>
          <FindingTimeline findings={findings} player={player} activeId={finding?.id ?? null} onOpen={openFinding}>
            <KeyframeStrip
              videoId={video.id}
              capture={timeline.data?.capture}
              keyframes={keyframes}
              findings={findings}
              player={player}
            />
          </FindingTimeline>
          <Tabs value={tab} onValueChange={(v) => setTab(v as Tab)}>
            <TabsList>
              <TabsTrigger value="comments">Comments ({commentList.length})</TabsTrigger>
              <TabsTrigger value="captures">Captures ({captures.length})</TabsTrigger>
            </TabsList>
            <TabsContent value="comments">
              {comments.isPending ? (
                <Skeleton className="mt-2 h-24 w-full" />
              ) : comments.error ? (
                <p className="py-4 text-sm text-destructive">Could not load comments.</p>
              ) : (
                <CommentsTab
                  comments={commentList}
                  findingByComment={findingByComment}
                  highlightId={finding?.id ?? null}
                  findingHref={findingHref}
                />
              )}
            </TabsContent>
            <TabsContent value="captures">
              <CapturesTab captures={[...captures].reverse()} videoId={video.id} />
            </TabsContent>
          </Tabs>
          <VideoHistory catalog={catalog} />
        </div>
        <div className="space-y-4 lg:sticky lg:top-4">
          <div className="h-96 lg:h-[calc(100vh-14rem)] lg:min-h-80">
            <TranscriptPane
              transcripts={transcripts.data ?? []}
              findings={findings}
              player={player}
              activeId={finding?.id ?? null}
              primaryKind={timeline.data?.transcript_kind ?? null}
            />
          </div>
          <EvidencePanel videoId={video.id} items={items} onOpen={openEvidence} />
        </div>
      </div>
    </div>
  )
}

export default function VideoDetailPage() {
  const { videoId = '' } = useParams()
  const [params] = useSearchParams()
  const video = useQuery({ queryKey: ['video', videoId], queryFn: () => getVideo(videoId) })
  const catalog = useVideoHistory(videoId, historyOffset(params.get('capture_offset')), historyOffset(params.get('run_offset')))
  const queue = useQuery({
    queryKey: ['queue', 'video', videoId],
    queryFn: () => listQueue({ video: videoId, latestOnly: false }),
    enabled: video.data != null,
  })

  if (video.isPending && !catalog.data) return <Skeleton className="h-96 w-full" />
  if (!video.data && catalog.isPending) return <Skeleton className="h-96 w-full" />
  if (!video.data && catalog.data) return <div className="space-y-4"><h1 className="text-2xl font-semibold">{catalog.data.video.title}</h1><p className="text-sm text-muted-foreground">{catalog.data.video.channel_id ?? videoId}</p>{video.isError && <p role="alert" className="text-sm text-destructive">Could not load video evidence.</p>}<VideoHistory catalog={catalog} /></div>
  if (!video.data && (video.isError || catalog.isError)) return <p role="alert" className="text-sm text-destructive">Could not load this video.</p>
  if (!video.data) {
    return (
      <div className="space-y-2">
        <h1 className="text-2xl font-semibold">Video not found</h1>
        <p className="text-sm text-muted-foreground">
          No video <span className="font-mono">{videoId}</span>.{' '}
          <Link to="/findings" className="underline">Back to findings</Link>
        </p>
      </div>
    )
  }
  if (queue.isPending) return <Skeleton className="h-96 w-full" />
  if (!queue.data) return <div className="space-y-4"><h1 className="text-2xl font-semibold">{video.data.video.title}</h1><p role="alert" className="text-sm text-destructive">Could not load findings for this video.</p><VideoHistory catalog={catalog} /></div>

  const all = queue.data.map(toVideoFinding)
  const active = all.find((f) => f.id === params.get('finding')) ?? null
  const capture = active?.capture ?? all.reduce((max, f) => (f.capture > max ? f.capture : max), '')
  const findings = all.filter((f) => f.capture === capture)
  const items = queue.data.filter((it) => it.finding.capture === capture)
  const finding = active
  const tParam = Number(params.get('t'))
  const t = params.get('t') !== null && Number.isFinite(tParam) ? tParam : null

  return <VideoView key={`${videoId}:${t}:${finding?.id}`} catalog={catalog} detail={video.data} findings={findings} items={items} finding={finding} t={t} />
}
