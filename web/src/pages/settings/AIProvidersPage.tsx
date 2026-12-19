import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { getAISettings, getJevSettings, putAISettings, setJevKey, testAI, type AIProvider, type AISettings } from '@/api/settings'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import SettingField from '@/components/settings/SettingField'
import { Switch } from '@/components/ui/switch'
import { Skeleton } from '@/components/ui/skeleton'

const names = { onejev: 'OneJev', jev: 'Jev' }

function ProviderTest({ provider, blocked }: { provider: AIProvider['provider']; blocked?: string }) {
  const test = useMutation({ mutationFn: () => testAI(provider) })
  return (
    <div className="space-y-2 border-t pt-4">
      <Button type="button" variant="outline" disabled={!!blocked || test.isPending} onClick={() => test.mutate()}>
        {test.isPending ? 'Testing…' : 'Test saved configuration'}
      </Button>
      {blocked && <p className="text-sm text-muted-foreground">{blocked}</p>}
      {!blocked && test.error && <p role="alert" className="text-sm text-destructive">Test failed: {test.error.message}</p>}
      {!blocked && test.data && <div role="status" className="space-y-1 text-sm">
        {(['text', 'image'] as const).map((kind) => {
          const result = test.data[kind]
          return <p key={kind}>{kind === 'text' ? 'Text' : 'Image'}: {result.ok ? 'Passed' : 'Failed'} — {result.detail}{result.latency_ms != null ? ` (${result.latency_ms} ms)` : ''}</p>
        })}
      </div>}
    </div>
  )
}

function ProvidersForm({ data, refreshing }: { data: AISettings; refreshing: boolean }) {
  const client = useQueryClient()
  const [editing, setEditing] = useState<{ base: AISettings; value: AISettings } | null>(null)
  const draft = editing?.value ?? data
  const [justSaved, setJustSaved] = useState(false)
  const [jevKey, setJevDraftKey] = useState('')
  const key = useQuery({ queryKey: ['jev-settings'], queryFn: getJevSettings })
  const save = useMutation({
    mutationFn: async (value: AISettings) => {
      const result = editing ? await putAISettings(value) : data
      if (editing) {
        client.setQueryData(['ai-settings'], result)
        setEditing(null)
      }
      if (jevKey.trim()) {
        const updated = await setJevKey(jevKey.trim())
        client.setQueryData(['jev-settings'], { key: updated })
        setJevDraftKey('')
      }
      return result
    },
    onSuccess: (result) => {
      client.setQueryData(['ai-settings'], result)
      void client.invalidateQueries({ queryKey: ['monitor-comment-queue'] })
      void client.invalidateQueries({ queryKey: ['dashboard', 'ai'] })
      setEditing(null)
      setJustSaved(true)
    },
  })
  const dirty = !!editing || !!jevKey.trim()
  const conflict = !!editing && JSON.stringify(editing.base) !== JSON.stringify(data)
  function edit(change: (current: AISettings) => AISettings) {
    setEditing((current) => {
      const base = current?.base ?? data
      const value = change(current?.value ?? data)
      return JSON.stringify(value) === JSON.stringify(base) ? null : { base, value }
    })
    setJustSaved(false)
  }
  function update(index: number, changes: Partial<AIProvider>) {
    edit((current) => ({ providers: current.providers.map((p, i) => i === index ? { ...p, ...changes } : p) }))
  }
  function move(index: number, direction: number) {
    edit((current) => {
      const providers = [...current.providers]
      const target = index + direction
      ;[providers[index], providers[target]] = [providers[target], providers[index]]
      return { providers }
    })
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle><h2>AI Providers</h2></CardTitle>
        <CardDescription>Configure local and cloud analysis providers.</CardDescription>
        <CardAction><div className="flex flex-wrap items-center gap-3">
          {dirty ? <span className="text-sm">Unsaved changes</span> : justSaved && <span role="status" className="text-sm">Saved</span>}
          <Button variant="outline" disabled={!dirty || save.isPending} onClick={() => { setEditing(null); setJevDraftKey(''); setJustSaved(false); save.reset() }}>Discard</Button>
          <Button disabled={!dirty || conflict || refreshing || save.isPending} onClick={() => save.mutate(draft)}>{save.isPending ? 'Saving…' : 'Save settings'}</Button>
        </div></CardAction>
      </CardHeader>
      <CardContent className="space-y-4">
      {save.error && <p role="alert" className="text-sm text-destructive">Could not save settings: {save.error.message}</p>}
      {conflict && <p role="alert" className="text-sm text-destructive">Saved settings changed while you were editing. Discard your changes to load the latest settings before editing again.</p>}
      {draft.providers.length === 0 && <p className="text-sm text-muted-foreground">No AI providers configured.</p>}
      <div className="space-y-4">
        {draft.providers.map((provider, index) => <Card key={provider.provider}>
          <CardHeader>
            <CardTitle className="flex flex-wrap items-center gap-2">{names[provider.provider]}</CardTitle>
            <CardAction className="flex items-center gap-2"><Badge variant="secondary">{provider.enabled ? 'Enabled' : 'Disabled'}</Badge><Switch aria-label={`Enable ${names[provider.provider]}`} checked={provider.enabled} disabled={save.isPending} onCheckedChange={enabled => update(index, { enabled })} /></CardAction>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" size="sm" disabled={save.isPending || index === 0} onClick={() => move(index, -1)} aria-label={`Move ${names[provider.provider]} up`}>Move up</Button>
              <Button variant="outline" size="sm" disabled={save.isPending || index === draft.providers.length - 1} onClick={() => move(index, 1)} aria-label={`Move ${names[provider.provider]} down`}>Move down</Button>
            </div>
            {provider.provider === 'onejev' && <SettingField label="Endpoint" display={provider.endpoint} value={provider.endpoint} onChange={endpoint => update(index, { endpoint: endpoint.trim() })} disabled={save.isPending} />}
            {provider.provider === 'jev' && <>
              <SettingField label="API key" display={jevKey ? 'Unsaved key' : key.data?.key.masked ?? ''} value={jevKey} onChange={setJevDraftKey} disabled={save.isPending} secret />
              {key.isError && <p role="alert" className="text-sm text-destructive">Could not load the saved key.</p>}
            </>}
            <ProviderTest key={JSON.stringify(data.providers.find(item => item.provider === provider.provider))} provider={provider.provider} blocked={dirty || save.isPending ? 'Save settings before testing.' : provider.provider === 'onejev' && !provider.endpoint ? 'Enter and save the OneJev endpoint first.' : undefined} />
          </CardContent>
        </Card>)}
      </div>
      </CardContent>
    </Card>
  )
}

export default function AIProvidersPage() {
  const settings = useQuery({ queryKey: ['ai-settings'], queryFn: getAISettings })
  if (!settings.data && settings.isError) return <Alert variant="destructive"><AlertTitle>Could not load AI providers</AlertTitle><AlertDescription>{settings.error.message} <Button variant="outline" size="sm" onClick={() => settings.refetch()}>Retry</Button></AlertDescription></Alert>
  if (!settings.data) return <Skeleton className="h-96 w-full" />
  return <>
    {settings.isRefetchError && <Alert variant="destructive"><AlertTitle>Could not refresh AI providers</AlertTitle><AlertDescription>{settings.error.message} <Button variant="outline" size="sm" onClick={() => settings.refetch()}>Retry</Button></AlertDescription></Alert>}
    <ProvidersForm data={settings.data} refreshing={settings.isFetching || settings.isRefetchError} />
  </>
}
