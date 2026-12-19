import { Cell, Pie, PieChart } from 'recharts'
import { ChartContainer, ChartTooltip, ChartTooltipContent, type ChartConfig } from '@/components/ui/chart'

export type DonutSlice = { key: string; label: string; value: number; color: string }

export default function Donut({ slices, centerLabel }: { slices: DonutSlice[]; centerLabel: string }) {
  const total = slices.reduce((sum, s) => sum + s.value, 0)
  const config = Object.fromEntries(slices.map((s) => [s.key, { label: s.label, color: s.color }])) satisfies ChartConfig
  const data = total > 0 ? slices.filter((s) => s.value > 0) : [{ key: 'empty', label: 'None', value: 1, color: 'var(--muted)' }]

  return (
    <div className="relative aspect-square w-[11.55rem] max-w-full">
      <ChartContainer config={config} className="relative z-10 aspect-square size-full">
        <PieChart>
          {total > 0 && (
            <ChartTooltip
              isAnimationActive={false}
              wrapperStyle={{ zIndex: 20 }}
              content={<ChartTooltipContent nameKey="key" hideLabel />}
            />
          )}
          <Pie
            data={data}
            dataKey="value"
            nameKey="key"
            innerRadius="68%"
            outerRadius="100%"
            paddingAngle={total > 0 && data.length > 1 ? 2 : 0}
            strokeWidth={0}
            isAnimationActive={false}
          >
            {data.map((s) => (
              <Cell key={s.key} fill={s.color} />
            ))}
          </Pie>
        </PieChart>
      </ChartContainer>
      <div className="pointer-events-none absolute inset-0 z-0 flex flex-col items-center justify-center">
        <span className="text-lg leading-tight font-semibold tabular-nums">{total}</span>
        <span className="text-[10px] text-muted-foreground">{centerLabel}</span>
      </div>
    </div>
  )
}
