import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckIcon } from '@/components/animate-ui/icons/check'
import { LoaderCircleIcon } from '@/components/animate-ui/icons/loader-circle'
import { useState } from 'react'
import PriorityList from '@/components/settings/sources/PriorityList'
import SourceCard from '@/components/settings/sources/SourceCard'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import {
  caps,
  getSourcesSettings,
  putSourcesSettings,
  setSourceKey,
  sourceLabel,
  type Cap,
  type SourceName,
  type SourcesSettings,
} from '@/api/settings'

type Draft = {
  enabled: Record<SourceName, boolean>
  priority: Record<Cap, SourceName[]>
  keys: Partial<Record<SourceName, string>>
}

function toDraft(data: SourcesSettings): Draft {
  return {
    enabled: Object.fromEntries(data.sources.map((s) => [s.name, s.enabled])) as Draft['enabled'],

    priority: Object.fromEntries(caps.map((c) => [c, [...(data.priority[c] ?? [])]])) as Draft['priority'],
    keys: {},
  }
}

function SourcesForm({ data }: { data: SourcesSettings }) {
  const queryClient = useQueryClient()
  const [saved, setSaved] = useState(toDraft(data))
  const [draft, setDraft] = useState(toDraft(data))
  const [justSaved, setJustSaved] = useState(false)

  const save = useMutation({
    mutationFn: async () => {
      const changed = data.sources.filter((s) => draft.enabled[s.name] !== s.enabled)
      await putSourcesSettings({
        sources: Object.fromEntries(changed.map((s) => [s.name, { enabled: draft.enabled[s.name] }])),
        priority: draft.priority,
      })

      setSaved({ ...draft, keys: saved.keys })
      for (const [name, value] of Object.entries(draft.keys)) {
        if (!value) continue
        try {
          await setSourceKey(name as SourceName, value)
        } catch (e) {
          throw new Error(
            `Settings saved, but the ${sourceLabel[name as SourceName]} key was not: ${e instanceof Error ? e.message : e}`,
          )
        }

        setDraft((d) => ({ ...d, keys: { ...d.keys, [name]: '' } }))
      }
    },
    onSuccess: () => setJustSaved(true),
    onSettled: () => Promise.all([
      queryClient.invalidateQueries({ queryKey: ['sources-settings'] }),
      queryClient.invalidateQueries({ queryKey: ['dashboard', 'sources'] }),
    ]),
  })

  const hasNewKey = Object.values(draft.keys).some(Boolean)
  const dirty =
    hasNewKey ||
    JSON.stringify(draft.enabled) !== JSON.stringify(saved.enabled) ||
    JSON.stringify(draft.priority) !== JSON.stringify(saved.priority)

  const paused = Object.fromEntries(data.sources.map((s) => [s.name, s.status === 'paused'])) as Record<SourceName, boolean>
  const emptyCaps = data.uncovered

  function edit(next: Partial<Draft>) {
    setJustSaved(false)
    setDraft({ ...draft, ...next })
  }

  return (
    <Card>
      <CardHeader><CardTitle><h2>Data Sources</h2></CardTitle><CardDescription>Configure collection providers and priority by data type.</CardDescription></CardHeader>
      <CardContent className="space-y-4">
      <div className="space-y-3">
        {data.sources.map((s) => (
          <SourceCard
            key={s.name}
            source={s}
            enabled={draft.enabled[s.name]}
            saving={save.isPending}
            onEnabledChange={(v) => edit({ enabled: { ...draft.enabled, [s.name]: v } })}
            newKey={draft.keys[s.name] ?? ''}
            onNewKeyChange={(v) => edit({ keys: { ...draft.keys, [s.name]: v } })}
          />
        ))}
      </div>

      <section className="space-y-3 rounded-md border p-3">
        <h3 className="font-medium">Source priority by data type</h3>
        <div>
          <p className="text-sm text-muted-foreground">
            For each data type, the first source is tried first. The next one is used only when the one before fails.
            Add sources to set their order. Unlisted sources follow in backend default order; unsupported sources are skipped.
          </p>
        </div>
        {emptyCaps.length > 0 && (
          <Alert variant="destructive">
            <AlertTitle>{emptyCaps.length === 1 ? 'A data type has' : `${emptyCaps.length} data types have`} no enabled source in saved settings</AlertTitle>
            <AlertDescription>{emptyCaps.join(', ')}</AlertDescription>
          </Alert>
        )}
        <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
          {caps.map((cap) => (
            <PriorityList
              key={cap}
              cap={cap}
              order={draft.priority[cap]}
              sources={data.sources.map((s) => s.name)}
              enabled={draft.enabled}
              paused={paused}
              changed={JSON.stringify(draft.priority[cap]) !== JSON.stringify(saved.priority[cap])}
              onChange={(order) => edit({ priority: { ...draft.priority, [cap]: order } })}
            />
          ))}
        </div>
      </section>
        <div className="flex flex-wrap items-center gap-3">
          {save.isError && <span role="alert" className="text-sm text-destructive">{save.error.message}</span>}
          {dirty ? (
            <Badge variant="outline" className="border-amber-500 text-amber-600">
              Unsaved changes
            </Badge>
          ) : justSaved ? (
            <span role="status" className="flex items-center gap-1 text-sm text-muted-foreground">
              <CheckIcon className="size-4" animate /> Saved
            </span>
          ) : null}
          <Button
            variant="outline"
            disabled={!dirty || save.isPending}
            onClick={() => {
              setDraft(saved)
              setJustSaved(false)
            }}
          >
            Discard
          </Button>
          <Button disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
            {save.isPending && <LoaderCircleIcon animate />}
            {save.isPending ? 'Saving…' : 'Save settings'}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

export default function SourcesPage() {
  const settings = useQuery({ queryKey: ['sources-settings'], queryFn: getSourcesSettings })

  if (settings.isError) {
    return (
      <Alert variant="destructive">
        <AlertTitle>Could not load sources</AlertTitle>
        <AlertDescription>
          <Button variant="outline" size="sm" onClick={() => settings.refetch()}>
            Retry
          </Button>
        </AlertDescription>
      </Alert>
    )
  }
  if (!settings.data) return <Skeleton className="h-96 w-full" />

  return <SourcesForm data={settings.data} />
}
