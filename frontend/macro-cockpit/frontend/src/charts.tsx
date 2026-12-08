export type ChartSeries = { id: string; label: string; points: [string, number][] }

export const PALETTE = ['#3B82F6', '#F79009', '#12B76A', '#A855F7', '#F04438', '#8E8E96']

const FG = 'hsl(var(--fg-secondary))'
const GRID = 'hsl(var(--border))'

/** 轻量 SVG 多序列趋势图 — 页面插件自包含, 不引入图表库。
 * rebased=true 时各序列按自身首值归一为 100, 用于不同量纲/频率的方向对比。 */
export function LineChart({ series, height = 190, unit = '%', rebased = false }: {
  series: ChartSeries[]; height?: number; unit?: string; rebased?: boolean
}) {
  const data: ChartSeries[] = rebased ? series.map(s => {
    const base = s.points.length > 1 ? s.points[0][1] : 0
    return { ...s, points: base ? s.points.map(p => [p[0], p[1] / base * 100] as [string, number]) : [] }
  }) : series
  const labelUnit = rebased ? '' : unit
  const decimals = rebased ? 1 : (unit === '%' ? 2 : 1)
  const pts = data.filter(s => s.points.length > 1)
  if (!pts.length) return <div style={{ height, display: 'grid', placeItems: 'center', fontSize: 12, color: FG }}>数据不足，无法绘制趋势</div>
  const W = 640, H = height, L = 46, R = 12, T = 12, B = 26
  const all = pts.flatMap(s => s.points.map(p => p[1]))
  let lo = Math.min(...all), hi = Math.max(...all)
  const pad = (hi - lo) * 0.12 || Math.abs(hi) * 0.02 || 1
  lo -= pad; hi += pad
  const count = Math.max(...pts.map(s => s.points.length))
  const x = (i: number, n: number) => L + (i / Math.max(1, n - 1)) * (W - L - R)
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B)
  const longest = pts.reduce((a, b) => a.points.length >= b.points.length ? a : b)
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} preserveAspectRatio="none" role="img"
        aria-label={`${pts.map(s => s.label).join('、')}趋势图`}>
        {[0, 0.5, 1].map(f => {
          const v = lo + f * (hi - lo)
          return <g key={f}>
            <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke={GRID} strokeWidth="0.5" />
            <text x={L - 6} y={y(v) + 3} textAnchor="end" fontSize="10" fill={FG}>{v.toFixed(rebased ? 0 : (unit === '%' ? 2 : 0))}</text>
          </g>
        })}
        {pts.map((s, i) => {
          const d = s.points.map((p, j) => `${j ? 'L' : 'M'}${x(j, s.points.length).toFixed(1)},${y(p[1]).toFixed(1)}`).join(' ')
          return <path key={s.id} d={d} fill="none" stroke={PALETTE[i % PALETTE.length]} strokeWidth="1.6"
            strokeLinejoin="round" strokeLinecap="round" />
        })}
        {[0, Math.floor(count / 2), count - 1].map((i, k) => {
          const p = longest.points[Math.min(i, longest.points.length - 1)]
          return <text key={k} x={x(Math.min(i, longest.points.length - 1), longest.points.length)}
            y={H - 7} textAnchor={k === 0 ? 'start' : k === 2 ? 'end' : 'middle'} fontSize="10" fill={FG}>{p?.[0]}</text>
        })}
      </svg>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, marginTop: 4, fontSize: 11, color: FG }}>
        {pts.map((s, i) => <span key={s.id} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
          <i style={{ width: 10, height: 2, background: PALETTE[i % PALETTE.length], display: 'inline-block' }} />
          {s.label} <b style={{ fontWeight: 500, color: 'hsl(var(--fg-primary))' }}>{s.points.at(-1)?.[1]?.toFixed(decimals)}{labelUnit}</b>
        </span>)}
      </div>
    </div>
  )
}

export function Sparkline({ points }: { points: [string, number][] }) {
  if (points.length < 2) return <div style={{ height: 36 }} />
  const vals = points.map(p => p[1])
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1
  const d = points.map((p, i) => `${i ? 'L' : 'M'}${(i / (points.length - 1) * 100).toFixed(1)},${(30 - (p[1] - lo) / span * 26).toFixed(1)}`).join(' ')
  return <svg viewBox="0 0 100 36" width="100%" height="36" preserveAspectRatio="none">
    <path d={d} fill="none" stroke="hsl(var(--accent))" strokeWidth="1.6" />
  </svg>
}
