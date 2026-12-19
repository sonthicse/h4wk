import { useMutation, useQueryClient } from '@tanstack/react-query'
import { CircleCheck, CircleX } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { LoaderCircleIcon } from '@/components/animate-ui/icons/loader-circle'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import SettingField from '@/components/settings/SettingField'
import { Switch } from '@/components/ui/switch'
import { formatVnDateTime } from '@/lib/format'
import { resumeSource, sourceLabel, testSource, type SourceInfo } from '@/api/settings'

type Props = {
  source: SourceInfo
  enabled: boolean
  saving: boolean
  onEnabledChange: (value: boolean) => void

  newKey: string
  onNewKeyChange: (value: string) => void
}

export default function SourceCard({ source, enabled, saving, onEnabledChange, newKey, onNewKeyChange }: Props) {
  const queryClient = useQueryClient()
  const name = sourceLabel[source.name]

  const test = useMutation({
    mutationFn: async () => ({ result: await testSource(source.name), testedAt: new Date().toISOString() }),
  })
  const resume = useMutation({
    mutationFn: () => resumeSource(source.name),
    onSuccess: () => Promise.all([
      queryClient.invalidateQueries({ queryKey: ['sources-settings'] }),
      queryClient.invalidateQueries({ queryKey: ['dashboard', 'sources'] }),
    ]),
  })

  return (
    <Card className="min-w-0">
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          {name}
          {!source.implemented && <Badge variant="outline">Not implemented</Badge>}
          {enabled && source.status === 'paused' && <Badge variant="destructive">Paused</Badge>}
        </CardTitle>
        <CardAction>
          <Switch checked={enabled} disabled={saving} onCheckedChange={onEnabledChange} aria-label={`Enable ${name}`} />
        </CardAction>
      </CardHeader>

      <CardContent className="space-y-4 text-sm">
        {source.status === 'paused' && (
          <div className="space-y-2 rounded-md border border-destructive/40 p-3">
            <p>
              Paused after {source.consecutive_failures} failures in a row
              {source.paused_until && <> until {formatVnDateTime(source.paused_until)}</>}.
            </p>
            {source.last_error && <p className="font-mono text-xs text-muted-foreground">{source.last_error}</p>}
            <Button size="sm" variant="outline" disabled={resume.isPending} onClick={() => resume.mutate()}>
              {resume.isPending && <LoaderCircleIcon animate />}
              {resume.isPending ? 'Resuming…' : 'Resume now'}
            </Button>
            {resume.isError && <p className="text-xs text-destructive">{resume.error.message}</p>}
          </div>
        )}

        {source.needs_key ? (
          <SettingField label="API key" display={newKey ? 'Unsaved key' : source.key?.masked ?? ''} value={newKey} onChange={onNewKeyChange} disabled={saving} secret />
        ) : (
          <p className="text-muted-foreground">No API key needed.</p>
        )}

        <div className="space-y-2 border-t pt-3">
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="outline" size="sm" disabled={saving || test.isPending} onClick={() => test.mutate()}>
              {test.isPending && <LoaderCircleIcon animate />}
              {test.isPending ? 'Testing…' : source.name === 'apify' || source.name === 'transcriptapi' ? 'Check key' : 'Test connection'}
            </Button>
            {newKey && <span className="text-xs text-muted-foreground">Tests the saved key, not the new one. Save first.</span>}
          {test.isError && <p role="alert" className="text-xs text-destructive">{test.error.message}</p>}
          {test.data && (
            <p
              role="status"
              className={`flex items-start gap-1.5 text-xs ${test.data.result.ok ? 'text-foreground' : 'text-destructive'}`}
            >
              {test.data.result.ok ? <CircleCheck className="mt-px size-3.5 shrink-0" /> : <CircleX className="mt-px size-3.5 shrink-0" />}
              <span>
                {test.data.result.detail}
                {test.data.result.latency_ms != null && <> ({test.data.result.latency_ms} ms)</>}{' '}
                <span className="text-muted-foreground">({formatVnDateTime(test.data.testedAt)})</span>
              </span>
            </p>
          )}
          </div>
        </div>
      </CardContent>
    </Card>
  )
}
