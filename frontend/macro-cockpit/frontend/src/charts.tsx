import { useState, type CSSProperties } from 'react'

export type ChartSeries = { id: string; label: string; points: [string, number][]; freq?: string; unit?: string }
export type TimeRange = { days: number; offset: number; anchor?: number; spanDays?: number }

export const PALETTE = ['#3B82F6', '#F79009', '#12B76A', '#A855F7', '#F04438', '#8E8E96']
export const RANGE_PRESETS: { label: string; days: number }[] = [
  { label: '1 年', days: 365 }, { label: '3 个月', days: 90 },
  { label: '1 个月', days: 30 }, { label: '20 天', days: 20 },
]

const FG = 'hsl(var(--fg-secondary))'
const GRID = 'hsl(var(--border))'
const MUTED = 'hsl(var(--fg-muted))'
const DAY = 86400000
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))

function parseDate(s: string): number {
  const t = Date.parse(s.length === 10 ? `${s}T00:00:00Z` : s)
  return Number.isFinite(t) ? t : 0
}

/** 所有序列覆盖的日期区间（毫秒）；只用于缩放控件上限与横轴刻度。 */
export function seriesDomain(series: ChartSeries[]): [number, number] {
  const stamps = series.flatMap(s => s.points.map(p => parseDate(p[0]))).filter(Boolean)
  if (!stamps.length) return [0, 0]
  return [Math.min(...stamps), Math.max(...stamps)]
}

/** 按日历天窗口截取；低频序列至少保留 3 个点，避免缩放到 20 天时图表空白。 */
export function filterByRange(series: ChartSeries[], range: TimeRange): ChartSeries[] {
  const [lo, hi] = seriesDomain(series)
  if (!lo || !hi) return series
  const span = Math.max(DAY, hi - lo)
  const modulus = range.spanDays ?? Math.ceil(span / DAY)
  const days = clamp(range.days, 7, Math.max(7, Math.ceil(span / DAY)))
  // anchor 取模块内所有序列的最晚日期，保证不同发布节奏的图表在同一历史窗口上对齐
  const end = (range.anchor ?? hi) - clamp(range.offset, 0, Math.max(0, Math.ceil(modulus) - days)) * DAY
  const start = end - days * DAY
  const minSpan: Record<string, number> = { weekly: 28, monthly: 100, quarterly: 400 }
  return series.map(s => {
    const minDays = minSpan[s.freq || ''] || days
    const from = Math.min(start, end - minDays * DAY)
    const pts = s.points.filter(p => {
      const t = parseDate(p[0])
      return t >= from && t <= end
    })
    return { ...s, points: pts.length >= 2 ? pts : s.points.slice(-3) }
  })
}

/** 模块级共享时间窗口；返回状态、setter 与渲染好的滑动条。 */
export function useTimeRange() {
  const [range, setRange] = useState<TimeRange>({ days: 365, offset: 0 })
  return { range, setRange }
}

const slider: CSSProperties = { flex: 1, minWidth: 90, height: 18, accentColor: 'hsl(var(--accent))' }
const chip = (active: boolean): CSSProperties => ({
  height: 22, padding: '0 8px', borderRadius: 6, fontSize: 11, cursor: 'pointer',
  border: `1px solid ${active ? 'hsl(var(--accent))' : GRID}`,
  background: active ? 'hsl(var(--accent))' : 'transparent',
  color: active ? '#fff' : FG,
})

/** 时间范围缩放条：预设 + 窗口长度滑杆 + 历史平移 scroll bar。 */
export function TimeRangeBar({ range, onChange, spanDays }: {
  range: TimeRange; onChange: (r: TimeRange) => void; spanDays: number
}) {
  const maxDays = clamp(Math.ceil(spanDays), 20, 1460)
  const days = clamp(range.days, 7, maxDays)
  const maxOffset = Math.max(0, Math.ceil(spanDays) - days)
  const offset = clamp(range.offset, 0, maxOffset)
  const setDays = (d: number) => onChange({ ...range, days: clamp(d, 7, maxDays), offset: Math.min(offset, Math.max(0, Math.ceil(spanDays) - d)) })
  return <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, marginBottom: 10 }}>
    <span style={{ fontSize: 11, color: MUTED }}>时间范围</span>
    {RANGE_PRESETS.map(p => <button key={p.days} type="button" style={chip(days === p.days)}
      onClick={() => onChange({ ...range, days: p.days, offset: 0 })}>{p.label}</button>)}
    <span style={{ fontSize: 11, color: FG, marginLeft: 4 }}>窗口 {days} 天</span>
    <input type="range" min={7} max={maxDays} step={1} value={days} style={slider}
      aria-label="缩放窗口长度（天）" onChange={e => setDays(Number(e.target.value))} />
    <span style={{ fontSize: 11, color: FG }}>回看 {offset} 天</span>
    <input type="range" min={0} max={maxOffset} step={1} value={offset} style={slider}
      aria-label="历史平移滚动条" onChange={e => onChange({ ...range, days, offset: Number(e.target.value) })} />
  </div>
}

const shortDate = (s: string) => s.length >= 10 ? s.slice(5) : s

/** 轻量 SVG 多序列趋势图 — 页面插件自包含, 不引入图表库。
 * rebased=true 时各序列按自身首值归一为 100, 用于不同量纲/频率的方向对比。 */
export function LineChart({ series, height = 190, unit = '%', rebased = false, range }: {
  series: ChartSeries[]; height?: number; unit?: string; rebased?: boolean; range?: TimeRange
}) {
  const shown = range ? filterByRange(series, range) : series
  const data: ChartSeries[] = rebased ? shown.map(s => {
    const base = s.points.length > 1 ? s.points[0][1] : 0
    return { ...s, points: base ? s.points.map(p => [p[0], p[1] / base * 100] as [string, number]) : [] }
  }) : shown
  const labelUnit = rebased ? '' : unit
  const axisUnit = rebased ? '起点=100' : (unit || '数值')
  const decimals = rebased ? 1 : (unit === '%' ? 2 : 1)
  const pts = data.filter(s => s.points.length > 1)
  if (!pts.length) return <div style={{ height, display: 'grid', placeItems: 'center', fontSize: 12, color: FG }}>数据不足，无法绘制趋势</div>
  const W = 640, H = height, L = 54, R = 14, T = 20, B = 30
  const all = pts.flatMap(s => s.points.map(p => p[1]))
  let lo = Math.min(...all), hi = Math.max(...all)
  const pad = (hi - lo) * 0.12 || Math.abs(hi) * 0.02 || 1
  lo -= pad; hi += pad
  const [domainLo, domainHi] = seriesDomain(pts)
  const span = Math.max(1, domainHi - domainLo)
  const x = (date: string) => L + ((parseDate(date) - domainLo) / span) * (W - L - R)
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B)
  const ticks = [0, 0.25, 0.5, 0.75, 1]
  const tickDates = [0, 0.25, 0.5, 0.75, 1].map(f => {
    const t = domainLo + f * span
    return { f, label: new Date(t).toISOString().slice(0, 10), x: L + f * (W - L - R) }
  })
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} preserveAspectRatio="none" role="img"
        aria-label={`${pts.map(s => s.label).join('、')}趋势图，纵轴 ${axisUnit}，横轴日期`}>
        <text x={L} y={12} fontSize="10" fill={MUTED}>纵轴 · {axisUnit}{rebased ? '' : (unit === '%' ? '（%）' : '')}</text>
        {ticks.map(f => {
          const v = lo + f * (hi - lo)
          return <g key={f}>
            <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke={GRID} strokeWidth="0.5" />
            <text x={L - 6} y={y(v) + 3} textAnchor="end" fontSize="10" fill={FG}>{v.toFixed(rebased ? 0 : (unit === '%' ? 2 : 1))}</text>
          </g>
        })}
        {tickDates.map((t, k) => <g key={k}>
          <line x1={t.x} x2={t.x} y1={T} y2={H - B} stroke={GRID} strokeWidth="0.4" strokeDasharray="2 3" opacity="0.55" />
          <text x={t.x} y={H - 15} textAnchor={k === 0 ? 'start' : k === 4 ? 'end' : 'middle'} fontSize="10" fill={FG}>{shortDate(t.label)}</text>
        </g>)}
        <text x={W - R} y={H - 3} textAnchor="end" fontSize="9" fill={MUTED}>横轴 · 日期（{tickDates[0]?.label} ~ {tickDates[4]?.label}）</text>
        {pts.map((s, i) => {
          const d = s.points.map((p, j) => `${j ? 'L' : 'M'}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join(' ')
          return <path key={s.id} d={d} fill="none" stroke={PALETTE[i % PALETTE.length]} strokeWidth="1.6"
            strokeLinejoin="round" strokeLinecap="round" />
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

/** 顶部三张卡的小图：完整横纵轴 + 单位 + 日期，避免只有一条无名折线。 */
export function AxisSparkline({ points, unit = '', window }: {
  points: [string, number][]; unit?: string; window?: string
}) {
  if (points.length < 2) return <div style={{ height: 76 }} />
  const W = 260, H = 76, L = 46, R = 8, T = 8, B = 18
  const vals = points.map(p => p[1])
  let lo = Math.min(...vals), hi = Math.max(...vals)
  const pad = (hi - lo) * 0.12 || Math.abs(hi) * 0.02 || 1
  lo -= pad; hi += pad
  const [d0, d1] = seriesDomain([{ id: 'x', label: '', points }])
  const span = Math.max(1, d1 - d0)
  const x = (date: string) => L + ((parseDate(date) - d0) / span) * (W - L - R)
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B)
  const d = points.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join(' ')
  const fmt = (v: number) => Math.abs(v) >= 1000 ? v.toFixed(0) : v.toFixed(2)
  return <div>
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} preserveAspectRatio="none" role="img"
      aria-label={`趋势图，纵轴 ${unit || '数值'}，横轴日期`}>
      {[0, 0.5, 1].map(f => {
        const v = lo + f * (hi - lo)
        return <g key={f}>
          <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke={GRID} strokeWidth="0.5" />
          <text x={L - 4} y={y(v) + 3} textAnchor="end" fontSize="9" fill={FG}>{fmt(v)}</text>
        </g>
      })}
      <path d={d} fill="none" stroke="hsl(var(--accent))" strokeWidth="1.6" strokeLinejoin="round" />
      <text x={L} y={H - 4} fontSize="9" fill={FG}>{shortDate(points[0][0])}</text>
      <text x={W - R} y={H - 4} textAnchor="end" fontSize="9" fill={FG}>{shortDate(points.at(-1)![0])}</text>
    </svg>
    <div style={{ fontSize: 10, color: MUTED, marginTop: 1 }}>
      纵轴 {unit || '数值'}{unit === '%' ? '（%）' : ''} · 横轴 日期{window ? ` · ${window}` : ''}
    </div>
  </div>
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
