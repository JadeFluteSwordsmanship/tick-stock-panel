import { useMemo } from 'react'
import { AlertTriangle, ArrowDownRight, BarChart3, CalendarRange, Info } from 'lucide-react'
import { fmtPct, priceColorClass } from '@/lib/format'
import type { StrategyBacktestTrade } from '@/lib/api'
import {
  buildRankStats, rankByEntryDay, rankOf, worstEntryDays, worstTrades,
} from './diagnosticsCalc'

/** 回测结果「亏损诊断」: 回答「为什么夏普是负的 / 哪几天哪几只最差 / 是不是第 5 名拖累」。 */
export function TradeDiagnostics({ trades, onTradeClick }: {
  trades: StrategyBacktestTrade[]
  onTradeClick: (trade: StrategyBacktestTrade) => void
}) {
  const ranked = useMemo(() => rankByEntryDay(trades), [trades])
  const rankStats = useMemo(() => buildRankStats(ranked), [ranked])
  const worst = useMemo(() => worstTrades(trades), [trades])
  const days = useMemo(() => worstEntryDays(trades), [trades])
  const avgPnl = trades.length ? trades.reduce((acc, t) => acc + Number(t.pnl_pct ?? 0), 0) / trades.length : 0
  const winRate = trades.length ? trades.filter(t => Number(t.pnl_pct ?? 0) > 0).length / trades.length : 0

  return (
    <div className="space-y-4 px-4 py-3">
      {/* 总览 */}
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-[11px] text-muted">
        <span className="inline-flex items-center gap-1.5 text-xs font-medium text-secondary"><AlertTriangle className="h-3.5 w-3.5 text-amber-400" />亏损诊断</span>
        <span>成交 <b className="num text-foreground">{trades.length}</b> 笔</span>
        <span>平均单笔 <b className={`num ${priceColorClass(avgPnl)}`}>{fmtPct(avgPnl)}</b></span>
        <span>胜率 <b className="num text-foreground">{fmtPct(winRate, 1)}</b></span>
        <span>单笔盈亏合计 <b className={`num ${priceColorClass(trades.reduce((a, t) => a + Number(t.pnl_pct ?? 0), 0))}`}>{fmtPct(trades.reduce((a, t) => a + Number(t.pnl_pct ?? 0), 0))}</b></span>
        <span className="text-muted/80">口径: 单票收益率, 未含费用与仓位权重</span>
      </div>

      {/* 按当日入选名次归因 */}
      <section>
        <div className="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-secondary">
          <BarChart3 className="h-3.5 w-3.5 text-accent" />按当日入选名次归因
          <span className="text-[10px] font-normal text-muted">（第 1 名 = 当日入场评分最高）</span>
        </div>
        {rankStats.length === 0 ? (
          <p className="rounded-card border border-border/60 px-3 py-3 text-[11px] text-muted">该策略的成交记录没有入场评分，无法按名次归因。</p>
        ) : (
          <div className="overflow-x-auto rounded-card border border-border/60">
            <table className="w-full min-w-[620px] text-sm">
              <thead className="bg-elevated text-left text-[11px] text-secondary">
                <tr>
                  <th className="px-3 py-2 font-medium">名次</th>
                  <th className="px-3 py-2 text-right font-medium">笔数</th>
                  <th className="px-3 py-2 text-right font-medium">平均单笔</th>
                  <th className="px-3 py-2 text-right font-medium">胜率</th>
                  <th className="px-3 py-2 text-right font-medium">累计</th>
                  <th className="px-3 py-2 text-right font-medium">最差一笔</th>
                </tr>
              </thead>
              <tbody>
                {rankStats.map(s => (
                  <tr key={s.rank} className="border-t border-border/50 text-xs hover:bg-elevated/40">
                    <td className="px-3 py-2 font-medium text-foreground">第 {s.rank} 名</td>
                    <td className="px-3 py-2 text-right num text-secondary">{s.count}</td>
                    <td className={`px-3 py-2 text-right num ${priceColorClass(s.avgPnl)}`}>{fmtPct(s.avgPnl)}</td>
                    <td className="px-3 py-2 text-right num text-secondary">{fmtPct(s.winRate, 1)}</td>
                    <td className={`px-3 py-2 text-right num ${priceColorClass(s.totalPnl)}`}>{fmtPct(s.totalPnl)}</td>
                    <td className={`px-3 py-2 text-right num ${priceColorClass(s.worstPnl)}`}>{fmtPct(s.worstPnl)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="mt-1 text-[10px] leading-4 text-muted">
          {rankStats.length > 1 && (
            <>拖累最大的是第 <b className="text-foreground">{rankStats.reduce((a, b) => a.totalPnl <= b.totalPnl ? a : b).rank}</b> 名（累计 {fmtPct(rankStats.reduce((a, b) => a.totalPnl <= b.totalPnl ? a : b).totalPnl)}）。</>
          )}{' '}
          若想验证「少买几只是否更好」，到「回测 → 验证 → 稳健优化」把「最终入选数」加入参数扫描，或直接在回测参数里改 top_rank 复测。
        </p>
      </section>

      {/* 最差交易 */}
      <section>
        <div className="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-secondary">
          <ArrowDownRight className="h-3.5 w-3.5 text-danger" />亏损最大的 12 笔
          <span className="text-[10px] font-normal text-muted">（点击行看 K 线回放）</span>
        </div>
        <div className="overflow-x-auto rounded-card border border-border/60">
          <table className="w-full min-w-[760px] text-sm">
            <thead className="bg-elevated text-left text-[11px] text-secondary">
              <tr>
                <th className="px-3 py-2 font-medium">入场日</th>
                <th className="px-3 py-2 font-medium">标的</th>
                <th className="px-3 py-2 text-right font-medium">当日名次</th>
                <th className="px-3 py-2 text-right font-medium">入场评分</th>
                <th className="px-3 py-2 text-right font-medium">单票盈亏</th>
                <th className="px-3 py-2 text-right font-medium">持仓</th>
                <th className="px-3 py-2 font-medium">离场</th>
              </tr>
            </thead>
            <tbody>
              {worst.map((t, i) => (
                <tr key={`${t.symbol}-${t.entry_date}-${t.exit_date}-${i}`}
                  onClick={() => onTradeClick(t)} role="button" tabIndex={0}
                  onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onTradeClick(t) } }}
                  title="点击查看该笔交易的K线回放"
                  className="border-t border-border/50 text-xs hover:bg-elevated/50 cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 focus-visible:ring-inset">
                  <td className="px-3 py-2 num text-secondary">{String(t.entry_date).slice(0, 10)}</td>
                  <td className="px-3 py-2">
                    <div className="font-medium text-foreground">{t.name || t.symbol}</div>
                    <div className="font-mono text-[10px] text-muted">{t.symbol}</div>
                  </td>
                  <td className="px-3 py-2 text-right num text-secondary">{rankOf(ranked, t) ? `第 ${rankOf(ranked, t)} 名` : '—'}</td>
                  <td className="px-3 py-2 text-right num text-muted">{t.entry_score == null ? '—' : Number(t.entry_score).toFixed(2)}</td>
                  <td className={`px-3 py-2 text-right num font-semibold ${priceColorClass(t.pnl_pct)}`}>{fmtPct(t.pnl_pct)}</td>
                  <td className="px-3 py-2 text-right num text-secondary">{t.duration} 天</td>
                  <td className="px-3 py-2 text-[11px] text-muted">{t.exit_reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* 最差入场日 */}
      <section>
        <div className="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-secondary">
          <CalendarRange className="h-3.5 w-3.5 text-amber-400" />表现最差的 10 个入场日
        </div>
        <div className="overflow-x-auto rounded-card border border-border/60">
          <table className="w-full min-w-[620px] text-sm">
            <thead className="bg-elevated text-left text-[11px] text-secondary">
              <tr>
                <th className="px-3 py-2 font-medium">入场日</th>
                <th className="px-3 py-2 text-right font-medium">当日单票盈亏合计</th>
                <th className="px-3 py-2 text-right font-medium">笔数</th>
                <th className="px-3 py-2 font-medium">当日建仓</th>
              </tr>
            </thead>
            <tbody>
              {days.map(d => (
                <tr key={d.date} className="border-t border-border/50 text-xs">
                  <td className="px-3 py-2 num text-foreground">{d.date}</td>
                  <td className={`px-3 py-2 text-right num font-semibold ${priceColorClass(d.totalPnl)}`}>{fmtPct(d.totalPnl)}</td>
                  <td className="px-3 py-2 text-right num text-secondary">{d.trades.length}</td>
                  <td className="px-3 py-2 text-[11px] text-muted">
                    {d.trades.map(t => `${t.name || t.symbol} ${fmtPct(t.pnl_pct)}`).join(' · ')}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <p className="flex items-start gap-1.5 border-t border-border/50 pt-2 text-[10px] leading-4 text-muted">
        <Info className="mt-0.5 h-3 w-3 shrink-0" />
        名次与最差日只用于解释历史表现，不构成参数优化结论；夏普为负通常来自因子本身在这些区间失效，而非单一名次。参数对比请在「验证」页做样本外检验，避免在同一段数据上挑参数。
      </p>
    </div>
  )
}
