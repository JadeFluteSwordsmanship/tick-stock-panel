import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Database, RefreshCw } from 'lucide-react'
import { api, type WeStockStockDragonTigerSeat } from '@/lib/api'
import { cn } from '@/lib/cn'

interface Props {
  symbol: string
  date: string
  height: number
}

function fmtAmount(value: number | null | undefined, signed = false): string {
  if (value == null || !Number.isFinite(value)) return '—'
  const abs = Math.abs(value)
  const prefix = signed && value > 0 ? '+' : value < 0 ? '-' : ''
  const amount = abs >= 1e8
    ? `${(abs / 1e8).toFixed(2)}亿`
    : abs >= 1e4
      ? `${(abs / 1e4).toFixed(2)}万`
      : abs.toFixed(2)
  return `${prefix}¥${amount}`
}

function amountClass(value: number | null | undefined): string {
  if (value == null || value === 0) return 'text-secondary'
  return value > 0 ? 'text-danger' : 'text-bear'
}

function SeatRow({ side, seat }: { side: 'buy' | 'sell'; seat: WeStockStockDragonTigerSeat }) {
  const primary = side === 'buy' ? seat.buy_amount : seat.sell_amount
  return (
    <div className="border-b border-border/40 px-2.5 py-2 last:border-b-0">
      <div className="flex min-w-0 items-center gap-2">
        <span className={cn(
          'grid h-5 w-8 shrink-0 place-items-center rounded text-[10px] font-semibold',
          side === 'buy' ? 'bg-danger/10 text-danger' : 'bg-bear/10 text-bear',
        )}>
          {side === 'buy' ? '买' : '卖'}{seat.rank}
        </span>
        <span className="min-w-0 flex-1 truncate text-[11px] text-foreground" title={seat.name}>{seat.name}</span>
        <span className={cn('shrink-0 font-mono text-[11px] font-semibold', side === 'buy' ? 'text-danger' : 'text-bear')}>
          {fmtAmount(primary)}
        </span>
      </div>
      <div className="mt-1 flex items-center gap-2 pl-10 font-mono text-[9px] text-muted">
        <span>买 {fmtAmount(seat.buy_amount)}</span>
        <span>卖 {fmtAmount(seat.sell_amount)}</span>
        <span className={amountClass(seat.net_amount)}>净 {fmtAmount(seat.net_amount, true)}</span>
        {seat.hot_money_tags && (
          <span className="ml-auto max-w-24 truncate rounded bg-accent/10 px-1 py-px text-accent" title={seat.hot_money_tags}>
            {seat.hot_money_tags}
          </span>
        )}
      </div>
    </div>
  )
}

export function WeStockStockDragonTigerPanel({ symbol, date, height }: Props) {
  const [reasonIndex, setReasonIndex] = useState(0)
  const query = useQuery({
    queryKey: ['westock-stock-dragon-tiger', symbol, date],
    queryFn: () => api.westockStockDragonTiger(symbol, date),
    enabled: !!symbol && !!date,
    staleTime: 10 * 60_000,
    retry: 1,
  })
  const reasons = query.data?.reasons ?? []
  useEffect(() => setReasonIndex(0), [symbol, date, reasons.length])
  const active = reasons[Math.min(reasonIndex, Math.max(0, reasons.length - 1))]
  const message = useMemo(() => {
    if (query.isError) return query.error instanceof Error ? query.error.message : '请求失败'
    return query.data?.message
  }, [query.data?.message, query.error, query.isError])

  if (query.isLoading) {
    return (
      <div className="flex items-center justify-center text-xs text-muted" style={{ minHeight: height }}>
        <RefreshCw className="mr-2 h-3.5 w-3.5 animate-spin" />加载龙虎榜明细…
      </div>
    )
  }

  if (!query.data || query.isError || query.data.state !== 'ok' || !active) {
    const unavailable = query.data?.state === 'source_unavailable'
    return (
      <div className="flex flex-col items-center justify-center px-6 text-center" style={{ minHeight: height }}>
        <Database className="mb-2 h-7 w-7 text-muted/50" />
        <div className="text-xs font-medium text-secondary">
          {unavailable ? 'WeStock CLI 不可用' : `${date} 未查到个股龙虎榜`}
        </div>
        <div className="mt-1 max-w-sm text-[10px] leading-4 text-muted">
          {message || '仅交易所公布龙虎榜的股票和日期会有营业部席位明细。'}
        </div>
        <button
          type="button"
          onClick={() => query.refetch()}
          className="mt-3 inline-flex items-center gap-1 rounded border border-border px-2 py-1 text-[10px] text-accent hover:bg-elevated"
        >
          <RefreshCw className="h-3 w-3" />重试
        </button>
      </div>
    )
  }

  return (
    <div className="flex min-h-0 flex-col bg-base/20" style={{ height }}>
      <div className="shrink-0 border-b border-border/50 px-3 py-2">
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="text-[11px] font-semibold text-foreground">{query.data.name || symbol} · 龙虎榜</div>
            <div className="mt-0.5 font-mono text-[9px] text-muted">{query.data.trade_date} · WeStock · 金额单位：元</div>
          </div>
          <button
            type="button"
            onClick={() => query.refetch()}
            className="rounded p-1 text-muted hover:bg-elevated hover:text-foreground"
            title="刷新龙虎榜"
          >
            <RefreshCw className={cn('h-3 w-3', query.isFetching && 'animate-spin')} />
          </button>
        </div>
        {reasons.length > 1 && (
          <div className="mt-2 flex gap-1 overflow-x-auto pb-0.5" aria-label="上榜原因">
            {reasons.map((reason, index) => (
              <button
                key={`${reason.reason}-${index}`}
                type="button"
                onClick={() => setReasonIndex(index)}
                title={reason.reason}
                className={cn(
                  'max-w-44 shrink-0 truncate rounded px-2 py-1 text-[9px] transition-colors',
                  reasonIndex === index ? 'bg-accent/15 text-accent' : 'bg-elevated/60 text-muted hover:text-secondary',
                )}
              >
                原因 {index + 1}
              </button>
            ))}
          </div>
        )}
        <div className="mt-2 text-[10px] leading-4 text-secondary" title={active.reason}>{active.reason}</div>
        <div className="mt-2 grid grid-cols-3 gap-1.5">
          <div className="rounded bg-danger/[0.07] px-2 py-1.5">
            <div className="text-[9px] text-muted">总买入</div>
            <div className="mt-0.5 font-mono text-[11px] font-semibold text-danger">{fmtAmount(active.total_buy)}</div>
          </div>
          <div className="rounded bg-bear/[0.07] px-2 py-1.5">
            <div className="text-[9px] text-muted">总卖出</div>
            <div className="mt-0.5 font-mono text-[11px] font-semibold text-bear">{fmtAmount(active.total_sell)}</div>
          </div>
          <div className="rounded bg-elevated/60 px-2 py-1.5">
            <div className="text-[9px] text-muted">净买入</div>
            <div className={cn('mt-0.5 font-mono text-[11px] font-semibold', amountClass(active.net_buy))}>
              {fmtAmount(active.net_buy, true)}
            </div>
          </div>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="border-b border-border/50 bg-danger/[0.04] px-2.5 py-1 text-[9px] font-semibold text-danger">买入营业部排行榜</div>
        {active.buyers.length > 0
          ? active.buyers.map(seat => <SeatRow key={`buy-${seat.rank}-${seat.name}`} side="buy" seat={seat} />)
          : <div className="px-3 py-3 text-[10px] text-muted">无买入席位明细</div>}
        <div className="border-y border-border/50 bg-bear/[0.04] px-2.5 py-1 text-[9px] font-semibold text-bear">卖出营业部排行榜</div>
        {active.sellers.length > 0
          ? active.sellers.map(seat => <SeatRow key={`sell-${seat.rank}-${seat.name}`} side="sell" seat={seat} />)
          : <div className="px-3 py-3 text-[10px] text-muted">无卖出席位明细</div>}
      </div>
    </div>
  )
}
