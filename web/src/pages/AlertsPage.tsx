import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigationType, useSearchParams } from 'react-router'
import { decideAlert, getAlert, listAlerts, markFinding, type Alert, type AlertFilters, type AlertStatus, type Severity } from '@/api/alerts'
import { ApiError } from '@/api/client'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'

const label = (value: string | null) => value ? value.replaceAll('_', ' ') : 'No effective findings'
const inputClass = 'w-full rounded-md border bg-background px-3 py-2 text-sm'

function evidenceText(finding: Alert['findings'][number]['finding']) {
  if (finding.quote) return finding.quote
  // Finding cũ có thể lưu mã băm thay cho nội dung hiển thị.
  if (finding.content === finding.location && /^[a-f0-9]{64}$/.test(finding.content)) {
    return 'No content available.'
  }
  return finding.content || 'No content available.'
}

function AlertDetail({ alert }: { alert: Alert }) {
  const client = useQueryClient()
  const [note, setNote] = useState('')
  const [message, setMessage] = useState('')
  const mutation = useMutation({
    mutationFn: (action: { status: Exclude<AlertStatus, 'pending'> } | { key: string; falsePositive: boolean }) =>
      'status' in action
        ? decideAlert(alert.video_id, { expected_version: alert.version, status: action.status, note })
        : markFinding(alert.video_id, action.key, { expected_version: alert.version, false_positive: action.falsePositive }),
    onSuccess: (updated) => {
      client.setQueryData(['alert', updated.video_id], updated)
      client.setQueriesData<import('@/api/client').Schemas['AlertPage']>({ queryKey: ['alerts'] }, (page) => page && ({
        ...page,
        items: page.items.map((item) => item.video_id === updated.video_id
          ? { video_id: updated.video_id, version: updated.version, status: updated.status, severity: updated.severity, active: updated.active }
          : item),
      }))
      client.invalidateQueries({ queryKey: ['alerts'] })
      setMessage('Saved.')
      setNote('')
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        setMessage('This alert changed. The latest version is being loaded; review it before trying again.')
        client.invalidateQueries({ queryKey: ['alert', alert.video_id] })
        client.invalidateQueries({ queryKey: ['alerts'] })
      } else setMessage(error.message)
    },
  })
  const detail = useQuery({ queryKey: ['alert', alert.video_id], queryFn: () => getAlert(alert.video_id) })
  const disabled = mutation.isPending || detail.isFetching || detail.isError

  return <div className="space-y-5">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div><h2 className="text-xl font-semibold break-all">{alert.video_id}</h2><p className="text-sm text-muted-foreground">Version {alert.version} · {label(alert.status)} · {label(alert.severity)}</p></div>
      <Button asChild variant="outline"><Link to={`/videos/${encodeURIComponent(alert.video_id)}`} onClick={() => { try { sessionStorage.setItem('alerts-scroll', JSON.stringify({ url: window.location.pathname + window.location.search, y: window.scrollY })) } catch { /* Không chặn điều hướng khi storage không khả dụng. */ } }}>Open Video</Link></Button>
    </div>
    <section className="space-y-3"><h3 className="font-semibold">Evidence</h3>
      {alert.findings.length === 0 && <p className="text-sm text-muted-foreground">No findings.</p>}
      {alert.findings.map(({ key, finding, false_positive }) => <div key={key} className="space-y-2 rounded-md border p-3">
        <div className="flex flex-wrap gap-2"><Badge variant="outline">{finding.source_kind}</Badge><Badge variant="outline">{finding.severity}</Badge>{false_positive && <Badge variant="secondary">False positive</Badge>}</div>
        <p className="whitespace-pre-wrap break-words text-sm">{evidenceText(finding)}</p>
        <p className="break-all text-xs text-muted-foreground">{finding.category} · {finding.entity ?? 'No entity'} · {finding.source_id} · {finding.location}</p>
        <Button size="sm" variant="outline" disabled={disabled} onClick={() => { setMessage(''); mutation.mutate({ key, falsePositive: !false_positive }) }}>{false_positive ? 'Undo false positive' : 'Mark false positive'}</Button>
      </div>)}
    </section>
    <section className="space-y-2"><h3 className="font-semibold">Review alert</h3>
      <label htmlFor="alert-note" className="text-sm">Note</label>
      <textarea id="alert-note" value={note} onChange={(event) => setNote(event.target.value)} className={inputClass} rows={3} />
      <div className="flex flex-wrap gap-2">{(['confirmed', 'false_positive', 'needs_evidence'] as const).map((status) => <Button key={status} variant="outline" disabled={disabled} onClick={() => { setMessage(''); mutation.mutate({ status }) }}>{label(status)}</Button>)}</div>
      {message && <p role="status" className="text-sm">{message}</p>}
    </section>
    <section className="space-y-2"><h3 className="font-semibold">Decision history</h3>
      {alert.decisions.length === 0 ? <p className="text-sm text-muted-foreground">No decisions yet.</p> : alert.decisions.map((decision, index) => <div key={index} className="rounded-md border p-3 text-sm"><p>{label(decision.status)} · {label(decision.severity)} · {decision.by} · {decision.at}</p><p className="whitespace-pre-wrap">{decision.note}</p></div>)}
    </section>
  </div>
}

export default function AlertsPage() {
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const navigationType = useNavigationType()
  const q = params.get('q') ?? ''
  const status = (params.get('status') ?? '') as AlertFilters['status']
  const severity = (params.get('severity') ?? '') as AlertFilters['severity']
  const rawOffset = Number(params.get('offset'))
  const offset = Number.isSafeInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0
  const selected = params.get('selected') ?? ''
  const filters = { q, status, severity, offset }
  const list = useQuery({ queryKey: ['alerts', filters], queryFn: () => listAlerts(filters), placeholderData: keepPreviousData })
  const detail = useQuery({ queryKey: ['alert', selected], queryFn: () => getAlert(selected), enabled: !!selected })
  useEffect(() => {
    if (list.isPending || (selected && detail.isPending)) return
    try {
      const saved = sessionStorage.getItem('alerts-scroll')
      if (!saved) return
      const position = JSON.parse(saved) as { url: string; y: number }
      if (navigationType === 'POP' && position.url === location.pathname + location.search && Number.isFinite(position.y)) {
        window.scrollTo(0, position.y)
      }
      sessionStorage.removeItem('alerts-scroll')
    } catch { /* Cuộn vẫn hoạt động nếu storage bị chặn. */ }
  }, [list.isPending, detail.isPending, selected, navigationType, location.pathname, location.search])
  function update(key: string, value: string, reset = false) {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value); else next.delete(key)
    if (reset) { next.delete('offset'); next.delete('selected') }
    setParams(next, { replace: key === 'q' })
  }
  return <div className="space-y-4"><h1 className="text-2xl font-semibold">Alerts</h1>
    <div className="grid items-start gap-6 lg:grid-cols-[minmax(18rem,0.9fr)_minmax(0,1.4fr)]">
      <section className="space-y-3" aria-label="Alert list">
        <label className="block text-sm">Search<input className={inputClass} value={q} onChange={(e) => update('q', e.target.value, true)} placeholder="Search video ID" /></label>
        <div className="grid grid-cols-2 gap-2"><label className="text-sm">Status<select className={inputClass} value={status} onChange={(e) => update('status', e.target.value, true)}><option value="">All statuses</option>{(['pending', 'confirmed', 'false_positive', 'needs_evidence'] as AlertStatus[]).map((s) => <option key={s} value={s}>{label(s)}</option>)}</select></label>
          <label className="text-sm">Severity<select className={inputClass} value={severity} onChange={(e) => update('severity', e.target.value, true)}><option value="">All severities</option>{(['critical', 'high', 'medium', 'low'] as Severity[]).map((s) => <option key={s} value={s}>{label(s)}</option>)}</select></label></div>
        {list.isPending && <p className="text-sm">Loading alerts…</p>}
        {list.error && <p role="alert" className="text-sm text-destructive">Could not load alerts: {list.error.message}</p>}
        {list.data && <><p className="text-sm text-muted-foreground">{list.data.total} alerts {list.isFetching && '· Refreshing…'}</p>
          {list.data.items.length === 0 && <p className="text-sm text-muted-foreground">No alerts match these filters.</p>}
          <div className="space-y-2">{list.data.items.map((item) => <button key={item.video_id} type="button" aria-pressed={selected === item.video_id} className={`w-full rounded-md border p-3 text-left text-sm hover:bg-accent ${selected === item.video_id ? 'border-primary bg-accent' : ''}`} onClick={() => update('selected', item.video_id)}><span className="block break-all font-medium">{item.video_id}</span><span className="text-muted-foreground">{label(item.status)} · {label(item.severity)} · v{item.version}</span></button>)}</div>
          <div className="flex gap-2"><Button variant="outline" size="sm" disabled={offset === 0 || list.isPlaceholderData} onClick={() => update('offset', String(Math.max(0, offset - 20)))}>Previous</Button><Button variant="outline" size="sm" disabled={offset + 20 >= list.data.total || list.isPlaceholderData} onClick={() => update('offset', String(offset + 20))}>Next</Button></div></>}
      </section>
      <section aria-label="Alert details" className="min-w-0 rounded-md border p-4">
        {!selected && <p className="text-sm text-muted-foreground">Select an alert to view its evidence and review it.</p>}
        {selected && detail.isPending && <p className="text-sm">Loading alert…</p>}
        {selected && detail.error && <p role="alert" className="text-sm text-destructive">Could not load alert: {detail.error.message}</p>}
        {selected && detail.data && <AlertDetail key={selected} alert={detail.data} />}
      </section>
    </div>
  </div>
}
