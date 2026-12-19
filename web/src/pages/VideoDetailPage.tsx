import { ExternalLink } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { Link, useParams, useSearchParams } from 'react-router'
import { getVideo, listComments } from '@/api/videos'
import VideoHistory, { CaptureReanalyze, historyOffset, useVideoHistory } from '@/components/video/VideoHistory'
import CommentsTab, { LinkedComment } from '@/components/video/CommentsTab'
import CapturesTab from '@/components/video/CapturesTab'
import VideoFindings from '@/components/video/VideoFindings'
import VideoMetrics from '@/components/video/VideoMetrics'
import { formatPublicationTime } from '@/lib/format'

export default function VideoDetailPage() {
  const { videoId = '' } = useParams()
  return <VideoDetail key={videoId} videoId={videoId} />
}

function VideoDetail({ videoId }: { videoId: string }) {
  const [params, setParams] = useSearchParams()
  const video = useQuery({ queryKey: ['video', videoId], queryFn: () => getVideo(videoId) })
  const catalog = useVideoHistory(videoId, historyOffset(params.get('capture_offset')), historyOffset(params.get('run_offset')))
  const comments = useQuery({ queryKey: ['comments', videoId], queryFn: () => listComments(videoId), enabled: !!video.data })
  const metadata = video.data?.video
  const linked = params.has('comment_id')
  const origin = params.get('return') ?? '/monitor'
  const back = /^\/(monitor|alerts|jobs)(?:\?|$)/.test(origin) ? origin : '/monitor'
  const captures = video.data?.captures ?? []
  const reanalysisCapture = captures.at(-1)?.id ?? catalog.data?.latest_run?.capture ?? catalog.data?.captures[0]?.capture
  const commentSearch = new URLSearchParams([...params].filter(([key]) => ['comment_id', 'evidence_video_id', 'kind', 'version', 'parent_id', 'parent_version'].includes(key))).toString()

  return <div className="space-y-5">
    <header className="flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0 space-y-1">
        {!back.startsWith('/monitor') && <Link className="text-sm underline" to={back}>Back to {back.startsWith('/alerts') ? 'Alerts' : 'Jobs'}</Link>}
        <h1 className="break-words text-3xl font-semibold">{metadata?.title ?? catalog.data?.video.title ?? videoId}</h1>
        {metadata && <p className="text-sm text-muted-foreground">{video.data?.channel?.title ?? metadata.channel_id}{metadata.published_at ? ` · Published ${formatPublicationTime(metadata.published_at)}` : ' · Publication time unavailable'}</p>}
      </div>
      <div className="flex flex-wrap items-start gap-2">
        {reanalysisCapture && <CaptureReanalyze key={reanalysisCapture} videoId={videoId} capture={reanalysisCapture} disabled={false} />}
      <a className="rounded-md border p-2 hover:bg-muted" aria-label="Open on YouTube (new tab)" title="Open on YouTube" href={`https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}`} target="_blank" rel="noreferrer"><ExternalLink aria-hidden="true" className="size-4" /></a>
      </div>
    </header>
    {!linked && !video.isPending && !catalog.isPending && !video.data && !catalog.data && <p role="alert">Could not load the video overview. <Link to="/alerts" className="underline">Back to Alerts</Link></p>}
    <VideoFindings
      videoId={videoId}
      catalog={catalog}
      savedMediaCapture={captures.findLast(c => c.has_media)?.id}
      duration={metadata?.duration_s}
      metrics={metadata && <VideoMetrics values={{ view_count: metadata.view_count, like_count: metadata.like_count, dislike_count: metadata.dislike_count, comment_count: metadata.comment_count, share_count: metadata.share_count }} />}
      tab={params.get('tab') ?? (linked ? 'comments' : params.has('run') ? 'history' : 'overview')}
      onTabChange={tab => setParams(previous => {
        const next = new URLSearchParams(previous)
        next.set('tab', tab)
        return next
      }, { preventScrollReset: true })}
      comments={<>
        {linked && <LinkedComment videoId={videoId} search={commentSearch} />}
        {comments.data ? <CommentsTab comments={comments.data} /> : comments.isFetching ? <p role="status">Loading comments…</p> : !linked && <p>Current comments are unavailable.</p>}
      </>}
      history={<><VideoHistory catalog={catalog} /><CapturesTab captures={[...captures].reverse()} videoId={videoId} /></>}
    />
  </div>
}
