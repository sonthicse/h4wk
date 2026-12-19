import { Eye, MessageCircle, Share2, ThumbsDown, ThumbsUp } from 'lucide-react'

const metrics = [
  ['view_count', 'Views', Eye],
  ['like_count', 'Likes', ThumbsUp],
  ['dislike_count', 'Dislikes', ThumbsDown],
  ['comment_count', 'Comments', MessageCircle],
  ['share_count', 'Shares', Share2],
] as const

export default function VideoMetrics({ values }: { values: Record<string, number | null | undefined> }) {
  return <dl className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
    {metrics.map(([key, label, Icon]) => <div key={key} className="flex items-center gap-1">
      <dt title={label}><Icon aria-hidden="true" className="size-4" /><span className="sr-only">{label}</span></dt>
      <dd title={values[key] == null ? `${label}: unavailable` : label} className="tabular-nums">
        {values[key]?.toLocaleString() ?? <><span aria-hidden="true">—</span><span className="sr-only">Unavailable</span></>}
      </dd>
    </div>)}
  </dl>
}
