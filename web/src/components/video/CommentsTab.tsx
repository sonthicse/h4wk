import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { formatVnDateTime } from '@/lib/format'
import { cn } from '@/lib/utils'
import { getCommentEvidence, type VideoComment } from '@/api/videos'

export function LinkedComment({ videoId, search }: { videoId: string; search: string }) {
  const evidence = useQuery({
    queryKey: ['comment-evidence', videoId, search],
    queryFn: () => getCommentEvidence(videoId, new URLSearchParams(search)),
    retry: false,
  })
  if (evidence.isPending) return <p role="status">Loading comment evidence…</p>
  if (!evidence.data) return <p role="alert">Original comment evidence cannot be opened.</p>
  const { comment, parent, historical, observed } = evidence.data
  return <section aria-label="Linked comment evidence" className="space-y-2 py-2">
    {historical && <p className="text-sm text-muted-foreground">Historical version used in analysis.</p>}
    {!observed && <p className="text-sm text-muted-foreground">No longer observed. Showing saved evidence.</p>}
    {parent && <CommentItem comment={parent} />}
    <CommentItem comment={comment} target={search} nested={!!parent} />
  </section>
}

function CommentItem({ comment, nested, target }: { comment: VideoComment; nested?: boolean; target?: string }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!target) return
    ref.current?.focus({ preventScroll: true })
    ref.current?.scrollIntoView({ block: 'center' })
  }, [target])
  return <div ref={ref} tabIndex={target ? -1 : undefined} aria-label={target ? 'Comment used in analysis' : undefined} role={target ? 'group' : undefined}
    className={cn('rounded-md border p-3 text-sm', nested && 'ml-8', target && 'ring-2 ring-destructive')}>
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
      <span className="min-w-0 break-all font-medium text-foreground">{comment.author_name ?? comment.author_channel_id ?? 'Unknown author'}</span>
      {comment.published_at && <span>{formatVnDateTime(comment.published_at)}</span>}
      {comment.like_count != null && <span>{comment.like_count} likes</span>}
    </div>
    <p className="mt-1 whitespace-pre-wrap break-words">{comment.text}</p>
  </div>
}

export default function CommentsTab({ comments }: { comments: VideoComment[] }) {
  if (!comments.length) return <p className="py-4 text-sm text-muted-foreground">No comments were collected.</p>
  const ids = new Set(comments.map(c => c.id))
  const replies = new Map<string, VideoComment[]>()
  for (const comment of comments) {
    if (!comment.parent_id || !ids.has(comment.parent_id)) continue
    const siblings = replies.get(comment.parent_id) ?? []
    siblings.push(comment)
    replies.set(comment.parent_id, siblings)
  }
  return <div className="space-y-2 py-2">{comments.filter(c => !c.parent_id || !ids.has(c.parent_id)).map(comment => <div key={comment.id} className="space-y-2">
    <CommentItem comment={comment} />
    {replies.get(comment.id)?.map(reply => <CommentItem key={reply.id} comment={reply} nested />)}
  </div>)}</div>
}
