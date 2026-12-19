import { CartesianGrid, Line, LineChart, XAxis, YAxis } from 'recharts'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import {
  ChartContainer,
  ChartLegend,
  ChartLegendContent,
  ChartTooltip,
  ChartTooltipContent,
  type ChartConfig,
} from '@/components/ui/chart'
import type { DayActivity } from '@/api/dashboard'

const config = {
  captures: { label: 'Collected', color: 'var(--dashboard-series-1)' },
  analyzed: { label: 'Analyzed', color: 'var(--dashboard-series-2)' },
} satisfies ChartConfig

function dayLabel(date: string) {
  const [, m, d] = date.split('-')
  return `${d}/${m}`
}

export default function ActivityChart({ data }: { data: DayActivity[] }) {
  return (
    <Card className="flex h-full min-h-0 flex-col">
      <CardHeader>
        <CardTitle>Processing activity</CardTitle>
        <CardDescription>Captures and completed analyses per day · last 14 days</CardDescription>
      </CardHeader>
      <CardContent className="flex min-h-0 flex-1 flex-col">
        <ChartContainer config={config} className="aspect-auto h-32 w-full">
          <LineChart data={data} accessibilityLayer>
            <CartesianGrid vertical={false} />
            <XAxis dataKey="date" tickFormatter={dayLabel} tickLine={false} axisLine={false} tickMargin={8} />
            <YAxis allowDecimals={false} tickLine={false} axisLine={false} width={24} />
            <ChartTooltip isAnimationActive={false} content={<ChartTooltipContent labelFormatter={(_, payload) => dayLabel(payload[0]?.payload.date)} />} />
            <ChartLegend content={<ChartLegendContent />} />
            <Line dataKey="captures" stroke="var(--color-captures)" strokeWidth={2} dot={{ r: 4 }} isAnimationActive={false} />
            <Line dataKey="analyzed" stroke="var(--color-analyzed)" strokeWidth={2} strokeDasharray="4 3" dot={false} isAnimationActive={false} />
          </LineChart>
        </ChartContainer>
          <table className="sr-only"><caption className="sr-only">Daily processing activity</caption>
            <thead><tr><th scope="col">Date</th><th scope="col">Collected</th><th scope="col">Analyzed</th></tr></thead>
            <tbody>{data.map(day => <tr key={day.date}><th scope="row" className="font-normal">{day.date}</th><td>{day.captures}</td><td>{day.analyzed}</td></tr>)}</tbody>
          </table>
      </CardContent>
    </Card>
  )
}
