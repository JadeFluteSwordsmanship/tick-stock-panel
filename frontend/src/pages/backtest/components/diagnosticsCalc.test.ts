import { describe, it, expect } from 'vitest'
import type { StrategyBacktestTrade } from '@/lib/api'
import { buildRankStats, rankByEntryDay, rankOf, sortTrades, worstEntryDays, worstTrades } from './diagnosticsCalc'

const t = (symbol: string, entry_date: string, pnl_pct: number, entry_score?: number): StrategyBacktestTrade => ({
  symbol, name: symbol, entry_date, exit_date: entry_date,
  entry_price: 10, exit_price: 10 * (1 + pnl_pct), pnl_pct,
  duration: 3, exit_reason: 'max_hold', entry_score,
})

const trades = [
  t('A', '2026-01-05', -0.10, 95),
  t('B', '2026-01-05', -0.02, 80),
  t('C', '2026-01-06', 0.05, 70),
]

describe('rankByEntryDay / buildRankStats', () => {
  it('按同一入场日的评分从高到低排名', () => {
    const ranked = rankByEntryDay(trades)
    expect(rankOf(ranked, trades[0])).toBe(1)
    expect(rankOf(ranked, trades[1])).toBe(2)
    expect(rankOf(ranked, trades[2])).toBe(1)
    const stats = buildRankStats(ranked)
    expect(stats.map(s => s.rank)).toEqual([1, 2])
    expect(stats[0].count).toBe(2)
    expect(stats[0].avgPnl).toBeCloseTo(-0.025)
    expect(stats[0].winRate).toBeCloseTo(0.5)
    expect(stats[0].worstPnl).toBeCloseTo(-0.10)
    expect(stats[1].totalPnl).toBeCloseTo(-0.02)
  })

  it('整组缺评分时不给名次, 避免错位归因', () => {
    expect(rankByEntryDay([t('A', '2026-01-05', -0.1, 95), t('B', '2026-01-05', 0.1)])).toEqual([])
  })

  it('用入场信号日分组而非成交日 (次日开盘成交口径)', () => {
    const withSignal: StrategyBacktestTrade = { ...t('A', '2026-01-06', -0.2, 60), entry_signal_date: '2026-01-05' }
    const ranked = rankByEntryDay([trades[0], withSignal])
    expect(rankOf(ranked, withSignal)).toBe(2)
  })
})

describe('worstTrades / worstEntryDays', () => {
  it('按盈亏升序挑出最差交易', () => {
    expect(worstTrades(trades, 2).map(x => x.symbol)).toEqual(['A', 'B'])
  })

  it('按入场日合计盈亏升序', () => {
    const days = worstEntryDays(trades, 1)
    expect(days[0].date).toBe('2026-01-05')
    expect(days[0].totalPnl).toBeCloseTo(-0.12)
    expect(days[0].trades).toHaveLength(2)
  })
})

describe('sortTrades', () => {
  it('不修改原数组, 且四种排序口径互异', () => {
    expect(sortTrades(trades, 'pnl_asc').map(x => x.symbol)).toEqual(['A', 'B', 'C'])
    expect(sortTrades(trades, 'pnl_desc').map(x => x.symbol)).toEqual(['C', 'B', 'A'])
    expect(sortTrades(trades, 'entry_desc').map(x => x.symbol)).toEqual(['C', 'A', 'B'])
    expect(trades.map(x => x.symbol)).toEqual(['A', 'B', 'C'])
  })
})
