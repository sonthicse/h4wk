import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { getAISettings, putAISettings, testAI, type AIProvider, type AISettings } from '@/api/settings'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'

const names = { onejev: 'OneJev', jev: 'Jev' }

function ProviderTest({ provider }: { provider: AIProvider['provider'] }) {
  const test = useMutation({ mutationFn: () => testAI(provider) })
  return (
    <div className="space-y-2 border-t pt-4">
      <Button type="button" variant="outline" disabled={test.isPending} onClick={() => test.mutate()}>
        {test.isPending ? 'Testing…' : 'Test saved configuration'}
      </Button>
      {test.error && <p role="alert" className="text-sm text-destructive">Test failed: {test.error.message}</p>}
      {test.data && <div role="status" className="space-y-1 text-sm">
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
  const save = useMutation({
    mutationFn: putAISettings,
    onSuccess: (result) => {
      client.setQueryData(['ai-settings'], result)
      setEditing(null)
      setJustSaved(true)
    },
  })
  const dirty = editing !== null && JSON.stringify(draft) !== JSON.stringify(editing.base)
  const conflict = dirty && JSON.stringify(editing.base) !== JSON.stringify(data)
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
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-semibold">AI providers</h2>
        <div className="flex flex-wrap items-center gap-3">
          {dirty ? <span className="text-sm">Unsaved changes</span> : justSaved && <span role="status" className="text-sm">Saved</span>}
          <Button variant="outline" disabled={!dirty || save.isPending} onClick={() => { setEditing(null); setJustSaved(false); save.reset() }}>Discard</Button>
          <Button disabled={!dirty || conflict || refreshing || save.isPending} onClick={() => save.mutate(draft)}>{save.isPending ? 'Saving…' : 'Save'}</Button>
        </div>
      </div>
      {save.error && <p role="alert" className="text-sm text-destructive">Could not save settings: {save.error.message}</p>}
      {conflict && <p role="alert" className="text-sm text-destructive">Saved settings changed while you were editing. Discard your changes to load the latest settings before editing again.</p>}
      <p className="text-sm text-muted-foreground">Providers are tried in order. If OneJev fails, an enabled Jev provider may send data to the cloud and incur charges. Enable only OneJev for local-only use. Tests use saved settings and may incur charges.</p>
      {draft.providers.length === 0 && <p className="text-sm text-muted-foreground">No AI providers configured.</p>}
      <div className="space-y-4">
        {draft.providers.map((provider, index) => <Card key={provider.provider}>
          <CardHeader><CardTitle>{index + 1}. {names[provider.provider]}</CardTitle></CardHeader>
          <CardContent className="space-y-4">
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" size="sm" disabled={save.isPending || index === 0} onClick={() => move(index, -1)} aria-label={`Move ${names[provider.provider]} up`}>Move up</Button>
              <Button variant="outline" size="sm" disabled={save.isPending || index === draft.providers.length - 1} onClick={() => move(index, 1)} aria-label={`Move ${names[provider.provider]} down`}>Move down</Button>
            </div>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={provider.enabled} disabled={save.isPending} onChange={(e) => update(index, { enabled: e.target.checked })} />Enable {names[provider.provider]}</label>
            <div className="space-y-1.5"><label htmlFor={`${provider.provider}-model`} className="text-sm font-medium">Model</label><Input id={`${provider.provider}-model`} value={provider.model} disabled={save.isPending} onChange={(e) => update(index, { model: e.target.value })} /></div>
            {provider.provider === 'onejev' && <div className="space-y-1.5"><label htmlFor="onejev-endpoint" className="text-sm font-medium">Local or LAN endpoint</label><Input id="onejev-endpoint" value={provider.endpoint} disabled={save.isPending} onChange={(e) => update(index, { endpoint: e.target.value })} /><p className="text-xs text-muted-foreground">Use a running OneJev server. Do not use port 8000 on the h4wk API host.</p></div>}
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={provider.images} disabled={save.isPending} onChange={(e) => update(index, { images: e.target.checked })} />Supports images</label>
            <ProviderTest provider={provider.provider} />
          </CardContent>
        </Card>)}
      </div>
    </div>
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
