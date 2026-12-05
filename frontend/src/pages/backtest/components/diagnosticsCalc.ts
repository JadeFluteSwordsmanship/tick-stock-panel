import type { StrategyBacktestTrade } from '@/lib/api'

/** 交易诊断的纯计算: 按「当日入选名次」归因、最差交易日与最差交易、交易明细排序。
 *
 * 名次的口径与策略选股一致: 同一入场信号日 (无信号日时退化为入场日) 内,
 * 按入场评分 entry_score 从高到低排序; 评分相同的用代码保证稳定顺序。
 * 没有 entry_score 的策略无法归因, 返回空数组由 UI 给出提示。
 */

export type TradeSortMode = 'exit_desc' | 'entry_desc' | 'pnl_asc' | 'pnl_desc'

export const TRADE_SORT_OPTIONS: { id: TradeSortMode; label: string }[] = [
  { id: 'exit_desc', label: '平仓日（新→旧）' },
  { id: 'entry_desc', label: '入场日（新→旧）' },
  { id: 'pnl_asc', label: '单票盈亏（差→好）' },
  { id: 'pnl_desc', label: '单票盈亏（好→差）' },
]

export interface RankedTrade {
  trade: StrategyBacktestTrade
  rank: number
}

export interface RankStat {
  rank: number
  count: number
  avgPnl: number
  winRate: number
  totalPnl: number
  worstPnl: number
}

export interface DayStat {
  date: string
  totalPnl: number
  trades: StrategyBacktestTrade[]
}

const pnl = (t: StrategyBacktestTrade) => Number(t.pnl_pct ?? 0)
const signalDay = (t: StrategyBacktestTrade) =>
  String(t.entry_signal_date ?? t.entry_date).slice(0, 10)

/** 给每笔交易标注它在当日入选名单里的名次 (1 = 因子/评分最高)。 */
export function rankByEntryDay(trades: StrategyBacktestTrade[]): RankedTrade[] {
  const groups = new Map<string, StrategyBacktestTrade[]>()
  for (const t of trades) {
    const key = signalDay(t)
    const list = groups.get(key)
    if (list) list.push(t)
    else groups.set(key, [t])
  }
  const out: RankedTrade[] = []
  for (const list of groups.values()) {
    // 整组都带评分才归因, 避免半组有值造成名次错位
    if (!list.every(t => typeof t.entry_score === 'number' && Number.isFinite(t.entry_score))) continue
    list.sort((a, b) => {
      const diff = Number(b.entry_score) - Number(a.entry_score)
      return diff !== 0 ? diff : String(a.symbol).localeCompare(String(b.symbol))
    })
    list.forEach((trade, i) => out.push({ trade, rank: i + 1 }))
  }
  return out
}

export function buildRankStats(ranked: RankedTrade[]): RankStat[] {
  const groups = new Map<number, number[]>()
  for (const { trade, rank } of ranked) {
    const list = groups.get(rank)
    if (list) list.push(pnl(trade))
    else groups.set(rank, [pnl(trade)])
  }
  return [...groups.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([rank, values]) => ({
      rank,
      count: values.length,
      avgPnl: values.reduce((a, b) => a + b, 0) / values.length,
      winRate: values.filter(v => v > 0).length / values.length,
      totalPnl: values.reduce((a, b) => a + b, 0),
      worstPnl: Math.min(...values),
    }))
}

export function worstTrades(trades: StrategyBacktestTrade[], limit = 12): StrategyBacktestTrade[] {
  return [...trades].sort((a, b) => pnl(a) - pnl(b)).slice(0, limit)
}

/** 最差入场日: 按当日所有建仓交易的单票盈亏合计排序 (与仓位无关, 便于看「哪几天」)。 */
export function worstEntryDays(trades: StrategyBacktestTrade[], limit = 10): DayStat[] {
  const groups = new Map<string, StrategyBacktestTrade[]>()
  for (const t of trades) {
    const key = signalDay(t)
    const list = groups.get(key)
    if (list) list.push(t)
    else groups.set(key, [t])
  }
  return [...groups.entries()]
    .map(([date, list]) => ({ date, totalPnl: list.reduce((acc, t) => acc + pnl(t), 0), trades: list }))
    .sort((a, b) => a.totalPnl - b.totalPnl)
    .slice(0, limit)
}

export function rankOf(ranked: RankedTrade[], trade: StrategyBacktestTrade): number | null {
  return ranked.find(r => r.trade === trade)?.rank ?? null
}

export function sortTrades(trades: StrategyBacktestTrade[], mode: TradeSortMode): StrategyBacktestTrade[] {
  const copy = [...trades]
  switch (mode) {
    case 'pnl_asc':
      return copy.sort((a, b) => pnl(a) - pnl(b))
    case 'pnl_desc':
      return copy.sort((a, b) => pnl(b) - pnl(a))
    case 'entry_desc':
      return copy.sort((a, b) => String(b.entry_date).localeCompare(String(a.entry_date)) || String(b.exit_date).localeCompare(String(a.exit_date)))
    default:
      return copy.sort((a, b) => String(b.exit_date).localeCompare(String(a.exit_date)) || String(b.entry_date).localeCompare(String(a.entry_date)))
  }
}
