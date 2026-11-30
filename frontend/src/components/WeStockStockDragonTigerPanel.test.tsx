// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '@/lib/api'
import { WeStockStockDragonTigerPanel } from './WeStockStockDragonTigerPanel'

let host: HTMLDivElement
let root: Root
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(() => {
  act(() => root.unmount())
  client.clear()
  host.remove()
  vi.restoreAllMocks()
})

const payload = {
  state: 'ok' as const,
  symbol: '300339.SZ',
  source_code: 'sz300339',
  name: '润和软件',
  trade_date: '2026-11-30',
  requested_date: '2026-11-30',
  close_price: 41.63,
  reason_count: 2,
  reasons: [
    {
      reason: '日收盘价涨幅达15%',
      total_buy: 574097900.76,
      total_sell: 375574747.42,
      net_buy: 198523153.34,
      buyers: [{ rank: 1, name: '深股通专用', buy_amount: 239231521.79, sell_amount: 80789462.28, net_amount: 158442059.51, hot_money_tags: '北向资金' }],
      sellers: [{ rank: 1, name: '机构专用', buy_amount: 10000000, sell_amount: 90000000, net_amount: -80000000, hot_money_tags: '' }],
    },
    {
      reason: '连续3个交易日内日收盘价格涨幅偏离值累计达30%',
      total_buy: 700000000,
      total_sell: 500000000,
      net_buy: 200000000,
      buyers: [{ rank: 1, name: '第二原因买方', buy_amount: 300000000, sell_amount: 0, net_amount: 300000000, hot_money_tags: '' }],
      sellers: [{ rank: 1, name: '第二原因卖方', buy_amount: 0, sell_amount: 200000000, net_amount: -200000000, hot_money_tags: '' }],
    },
  ],
}

it('renders buy/sell seats and switches independent listing reasons', async () => {
  const load = vi.spyOn(api, 'westockStockDragonTiger').mockResolvedValue(payload)
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <WeStockStockDragonTigerPanel symbol="300339.SZ" date="2026-11-30" height={420} />
      </QueryClientProvider>,
    )
  })
  await vi.waitFor(() => expect(host.textContent).toContain('深股通专用'))

  expect(load).toHaveBeenCalledWith('300339.SZ', '2026-11-30')
  expect(host.textContent).toContain('买1')
  expect(host.textContent).toContain('卖1')
  expect(host.textContent).toContain('机构专用')
  expect(host.textContent).toContain('总买入')
  expect(host.textContent).toContain('净买入')
  expect(host.textContent).toContain('北向资金')

  const reason2 = [...host.querySelectorAll('button')].find(button => button.textContent?.trim() === '原因 2')!
  await act(async () => reason2.click())
  expect(host.textContent).toContain('第二原因买方')
  expect(host.textContent).toContain('第二原因卖方')
  expect(host.textContent).not.toContain('深股通专用')
})

it('shows a fail-closed empty state when the stock was not listed', async () => {
  vi.spyOn(api, 'westockStockDragonTiger').mockResolvedValue({
    state: 'no_data',
    symbol: '600519.SH',
    requested_date: '2026-11-30',
    message: '该股票在请求日期无龙虎榜明细',
  })
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <WeStockStockDragonTigerPanel symbol="600519.SH" date="2026-11-30" height={420} />
      </QueryClientProvider>,
    )
  })
  await vi.waitFor(() => expect(host.textContent).toContain('未查到个股龙虎榜'))
  expect(host.textContent).toContain('该股票在请求日期无龙虎榜明细')
})
