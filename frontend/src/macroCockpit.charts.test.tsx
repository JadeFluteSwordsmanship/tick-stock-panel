// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { describe, expect, it, vi } from 'vitest'
import { filterByRange, seriesDomain, TimeRangeBar, type ChartSeries } from '../macro-cockpit/frontend/src/charts'

const daily: ChartSeries = {
  id: 'DGS2', label: '2Y', freq: 'daily',
  points: [['2025-01-01', 3], ['2025-06-01', 4], ['2025-11-01', 5], ['2026-03-01', 6], ['2026-12-01', 7]],
}
const monthly: ChartSeries = {
  id: 'CPI_YOY', label: 'CPI 同比', freq: 'monthly',
  points: Array.from({ length: 24 }, (_, i) => {
    const y = 2025 + Math.floor(i / 12), m = i % 12 + 1
    return [`${y}-${String(m).padStart(2, '0')}-01`, 2 + i * 0.05] as [string, number]
  }),
}

describe('宏观图表时间窗口', () => {
  it('默认一年只保留近一年日频点，月频至少保留 3 个点', () => {
    const [lo, hi] = seriesDomain([daily])
    expect(new Date(lo).toISOString().slice(0, 10)).toBe('2025-01-01')
    expect(new Date(hi).toISOString().slice(0, 10)).toBe('2026-12-01')
    const out = filterByRange([daily, monthly], { days: 365, offset: 0, spanDays: 700 })
    expect(out[0].points.map(p => p[0])).toEqual(['2026-03-01', '2026-12-01'])
    expect(out[1].points.length).toBeGreaterThanOrEqual(3)
  })

  it('回看滚动条把窗口平移到更早的历史区间', () => {
    const out = filterByRange([daily], { days: 365, offset: 330, spanDays: 700 })
    expect(out[0].points.map(p => p[0])).toEqual(['2025-06-01', '2025-11-01'])
  })

  it('时间范围条提供预设与两个滑杆，预设点击下发新范围', async () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    const onChange = vi.fn()
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    await act(async () => { root.render(<TimeRangeBar range={{ days: 365, offset: 0 }} onChange={onChange} spanDays={800} />) })
    expect(host.textContent).toContain('窗口 365 天')
    expect(host.textContent).toContain('1 年')
    expect(host.querySelector('[aria-label="缩放窗口长度（天）"]')).toBeTruthy()
    expect(host.querySelector('[aria-label="历史平移滚动条"]')).toBeTruthy()
    const btn = [...host.querySelectorAll('button')].find(b => b.textContent === '3 个月')
    await act(async () => { btn?.click() })
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ days: 90, offset: 0 }))
    await act(async () => root.unmount())
    host.remove()
  })
})
