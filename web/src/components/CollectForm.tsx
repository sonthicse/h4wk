import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { collect, type CollectLevel } from '@/api/jobs'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'

export default function CollectForm() {
  const client = useQueryClient()
  const [input, setInput] = useState('')
  const [level, setLevel] = useState<CollectLevel>('full')
  const [force, setForce] = useState(false)
  const create = useMutation({
    mutationFn: () => collect(input.trim(), level, force),
    onSuccess: () => {
      setInput('')
      setForce(false)
      void client.invalidateQueries({ queryKey: ['jobs-page'] })
    },
  })
  const jobs = create.data ?? []
  const jobsLink = `/jobs?${new URLSearchParams({ scope: 'all', ...(jobs.length === 1 ? { selected: jobs[0].id } : {}) })}`

  return <Card id="collect" className="scroll-mt-4">
    <CardHeader><CardTitle>Collect</CardTitle></CardHeader>
    <CardContent>
      <form className="space-y-3" onSubmit={(event) => {
        event.preventDefault()
        if (input.trim() && !create.isPending) create.mutate()
      }}>
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <div className="min-w-0 flex-1 space-y-2">
            <Label htmlFor="collect-input">YouTube video or playlist link or ID</Label>
            <Input id="collect-input" required value={input} onChange={(event) => setInput(event.target.value)} disabled={create.isPending} />
          </div>
          <div className="space-y-2">
            <Label htmlFor="collect-level">Level</Label>
            <Select value={level} onValueChange={(value) => setLevel(value as CollectLevel)} disabled={create.isPending}>
              <SelectTrigger id="collect-level" className="w-36"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="metadata">metadata</SelectItem>
                <SelectItem value="text">text</SelectItem>
                <SelectItem value="full">full</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <Button type="submit" disabled={!input.trim() || create.isPending}>{create.isPending ? 'Sending…' : 'Collect'}</Button>
        </div>
        <div className="flex items-center gap-2">
          <Checkbox id="collect-force" checked={force} onCheckedChange={(value) => setForce(value === true)} disabled={create.isPending} />
          <Label htmlFor="collect-force" className="font-normal text-muted-foreground">Collect again even if collected in the last 10 minutes</Label>
        </div>
        {create.isSuccess && <p role="status" className="text-sm">
          {jobs.length ? `Submitted ${jobs.length} ${jobs.length === 1 ? 'job' : 'jobs'}.` : 'No new jobs submitted.'}{' '}
          <Link to={jobsLink} className="underline">View Jobs</Link>
        </p>}
        {create.isError && <p role="alert" className="text-sm text-destructive">{create.error.message}</p>}
      </form>
    </CardContent>
  </Card>
}
