// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { StrategyBacktestTrade } from '@/lib/api'
import { TradeDiagnostics } from './TradeDiagnostics'

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.restoreAllMocks()
})

const trade = (symbol: string, pnl: number, score: number): StrategyBacktestTrade => ({
  symbol, name: symbol, entry_date: '2026-06-15', exit_date: '2026-06-18',
  entry_price: 10, exit_price: 10 * (1 + pnl), pnl_pct: pnl,
  duration: 3, exit_reason: 'max_hold', entry_score: score,
})

describe('TradeDiagnostics', () => {
  it('渲染名次归因 / 最差交易 / 最差入场日, 并可点行回放', async () => {
    const onTradeClick = vi.fn()
    const trades = [trade('A', -0.33, 100), trade('B', -0.05, 80)]
    await act(async () => root.render(<TradeDiagnostics trades={trades} onTradeClick={onTradeClick} />))
    const text = host.textContent ?? ''
    expect(text).toContain('亏损诊断')
    expect(text).toContain('按当日入选名次归因')
    expect(text).toContain('第 1 名')
    expect(text).toContain('第 2 名')
    expect(text).toContain('亏损最大的 12 笔')
    expect(text).toContain('表现最差的 10 个入场日')
    expect(text).toContain('A')
    const row = [...host.querySelectorAll('tr')].find(r => r.textContent?.includes('A'))
    await act(async () => row?.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(onTradeClick).toHaveBeenCalledWith(trades[0])
  })

  it('无入场评分时明确提示无法归因', async () => {
    const t = trade('A', -0.1, 90)
    delete (t as any).entry_score
    await act(async () => root.render(<TradeDiagnostics trades={[t]} onTradeClick={() => {}} />))
    expect(host.textContent).toContain('无法按名次归因')
  })
})
