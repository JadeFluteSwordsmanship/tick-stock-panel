// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { beforeAll, expect, it } from 'vitest'

const snap = {
  as_of: '2026-12-07', generated_at: '2026-12-07T22:00:00', groups: {},
  cards: [{ id: 'DXY', label: '美元指数 DXY', value: 104.94, date: '2026-12-04', delta: 2.6, delta_label: '近20个交易日', points: [], source: 'WeStock', stale: false }],
  series: {}, status: { sources: [], errors: [], note: 'note' },
  rules: { headline: '测试总览', changes: [], drivers: [], a_share: { beneficiaries: [], pressured: [], pricing: [], caveat: 'caveat' }, window_note: 'w' },
  ai: null,
}

beforeAll(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  ;(window as any).__TSP_EXT__ = {
    api: { extensionRequest: async (_id: string, path: string) => path === 'explain' ? { ai_generated: false, error: 'x' } : snap },
    QK: {}, cn: () => '', format: {},
  }
})

it('renders the cockpit page from the managed extension bundle', async () => {
  const { MacroCockpit } = await import('../macro-cockpit/frontend/src/MacroCockpit')
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  await act(async () => { root.render(<MacroCockpit />) })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('全球宏观驾驶舱')
  expect(host.textContent).toContain('宏观速览')
  expect(host.textContent).toContain('美国货币政策与利率')
  expect(host.textContent).toContain('美元指数 DXY')
  await act(async () => root.unmount())
  host.remove()
})
