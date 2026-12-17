import { CountingNumber } from '@animate-ui/react/primitives/texts/counting-number'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import ActivityChart from '@/components/dashboard/ActivityChart'
import EventFeed from '@/components/dashboard/EventFeed'
import FeaturedVideoCard from '@/components/dashboard/FeaturedVideoCard'
import UsageCard from '@/components/dashboard/UsageCard'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { getAlertDashboard, getDashboard } from '@/api/dashboard'

const severities = ['critical', 'high', 'medium', 'low'] as const

const cardLink =
  'block rounded-xl transition-colors focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none [&>*]:hover:bg-muted/40'

function StatCard({ label, value, to }: { label: string; value: number; to: string }) {
  return (
    <Link to={to} aria-label={`${label}: ${value}`} className={cardLink}>
      <Card className="h-full">
        <CardHeader>
          <CardDescription>{label}</CardDescription>
          <CardTitle className="text-3xl tabular-nums">
            <CountingNumber number={value} />
          </CardTitle>
        </CardHeader>
      </Card>
    </Link>
  )
}

export default function DashboardPage() {

  const stats = useQuery({ queryKey: ['dashboard'], queryFn: getDashboard, refetchInterval: 5000 })
  const alerts = useQuery({ queryKey: ['dashboard', 'alerts'], queryFn: getAlertDashboard, refetchInterval: 5000 })

  if (stats.isPending) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-28 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    )
  }

  if (!stats.data) {
    return (
      <Alert variant="destructive">
        <AlertTitle>Could not load the dashboard</AlertTitle>
        <AlertDescription>Try reloading the page.</AlertDescription>
      </Alert>
    )
  }

  const d = stats.data

  return (
    <div className="flex flex-col gap-4 lg:h-[calc(100svh-6rem)]">
      <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(0,9fr)_minmax(0,11fr)]">
        <div className="-m-1 flex min-h-0 flex-col gap-4 p-1">
          <div className="grid shrink-0 grid-cols-[minmax(0,2fr)_minmax(0,1fr)] items-start gap-4">
            <FeaturedVideoCard topVideoId={d.top_video?.id ?? null} />
            <div className="flex flex-col gap-4">
              <StatCard label="Watched channels" value={d.channel_count} to="/watchlist" />
              <StatCard label="Videos collected" value={d.video_count} to="/videos" />
              <StatCard label="Captures" value={d.capture_count} to="/monitor#collect" />
            </div>
          </div>
          <div className="min-h-0 flex-1">
            <ActivityChart data={d.activity} />
          </div>
        </div>
        <div className="-m-1 min-h-0 overflow-y-auto p-1 pr-2">
          <div className="grid grid-cols-2 gap-4">
            {stats.isError && <Alert variant="destructive" className="col-span-2"><AlertTitle>Could not refresh the dashboard</AlertTitle><AlertDescription>Showing the last available data.</AlertDescription></Alert>}
            {alerts.isError && <Alert variant="destructive" className="col-span-2"><AlertTitle>Could not load alert counts</AlertTitle><AlertDescription>{alerts.data ? 'Showing the last available counts.' : 'Try reloading the page.'}</AlertDescription></Alert>}
            {alerts.data ? <>
              <StatCard label="Pending alerts" value={alerts.data.pending} to="/alerts?status=pending" />
              <Card><CardHeader><CardTitle>Alerts by severity</CardTitle><CardDescription>All active alerts</CardDescription></CardHeader><CardContent><ul className="space-y-1.5">{severities.map((severity) => <li key={severity} className="flex items-center justify-between gap-2"><Badge variant="outline">{severity}</Badge><span className="tabular-nums">{alerts.data.by_severity[severity]}</span></li>)}</ul></CardContent></Card>
            </> : alerts.isPending ? <Skeleton className="col-span-2 h-28 w-full" /> : null}
            <EventFeed />
            <UsageCard youtubeQuota={d.youtube_quota} supadataCredits={d.supadata_credits} jevUsage={d.jev_usage} />
          </div>
        </div>
      </div>
    </div>
  )
}
