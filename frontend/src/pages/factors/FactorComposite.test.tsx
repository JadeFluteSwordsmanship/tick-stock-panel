// @vitest-environment jsdom
/** 复合因子候选列表回归: 自定义因子必须可选, 归档因子不作为新组合候选。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { FactorComposite } from './FactorComposite'

const mocks = vi.hoisted(() => ({ library: vi.fn(), create: vi.fn() }))
vi.mock('@/lib/api', () => ({
  api: { factorLibrary: mocks.library, factorCompositeCreate: mocks.create },
}))
vi.mock('@/components/Toast', () => ({ toast: vi.fn() }))

const base = { id: 'momentum_5d', label: '5日动量', group: '动量', kind: 'base' }
const custom = { id: 'uf_alpha012', label: 'Alpha012 高开偏离×收盘偏离', group: 'Alpha量价', kind: 'custom', status: 'draft' }
const archived = { id: 'uf_vwap_proxy', label: 'VWAP 代理', group: 'Alpha中间量', kind: 'custom', status: 'draft', archived: true }
const composite = { id: 'cf_old', label: '旧组合', group: '组合', kind: 'composite' }

const container = document.createElement('div')
document.body.appendChild(container)
let root: Root
let qc: QueryClient
const tick = () => new Promise(resolve => setTimeout(resolve, 0))

async function render() {
  await act(async () => {
    root.render(<QueryClientProvider client={qc}><FactorComposite /></QueryClientProvider>)
  })
  await act(async () => { await tick() })
}

function button(text: string): HTMLButtonElement {
  const found = [...container.querySelectorAll('button')].find(b => b.textContent?.includes(text))
  if (!found) throw new Error(`按钮未找到: ${text}`)
  return found as HTMLButtonElement
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  root = createRoot(container)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  mocks.library.mockReset().mockResolvedValue({ factors: [base, custom, archived, composite] })
  mocks.create.mockReset().mockResolvedValue({ ok: true, id: 'cf_new', version: 1 })
})
afterEach(() => { act(() => root.unmount()); qc.clear(); container.innerHTML = '' })

it('自定义因子出现在候选里，归档因子与复合因子不出现', async () => {
  await render()
  const text = container.textContent ?? ''
  expect(text).toContain('5日动量')
  expect(text).toContain('Alpha012 高开偏离×收盘偏离')
  expect(text).toContain('自定义 · 草稿')
  expect(text).not.toContain('VWAP 代理')
  expect(text).not.toContain('旧组合')
})

it('选中两个自定义因子后可以注册复合因子', async () => {
  await render()
  await act(async () => { button('Alpha012 高开偏离×收盘偏离').click() })
  // 第二个成员用内置因子, 保证 >= 2 个成员
  await act(async () => { button('5日动量').click() })
  expect(button('注册复合因子').disabled).toBe(true) // 名称必填
  const nameInput = container.querySelector('input[placeholder="组合名称 (必填)"]') as HTMLInputElement
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  await act(async () => {
    setter.call(nameInput, '我的组合')
    nameInput.dispatchEvent(new Event('input', { bubbles: true }))
  })
  expect(button('注册复合因子').disabled).toBe(false)
  await act(async () => { button('注册复合因子').click() })
  await act(async () => { await tick() })
  expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({
    label: '我的组合',
    members: { uf_alpha012: 1, momentum_5d: 1 },
  }))
})

it('搜索支持按分组名过滤自定义因子', async () => {
  await render()
  const search = container.querySelector('input[placeholder="搜索因子加入组合"]') as HTMLInputElement
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  await act(async () => {
    setter.call(search, 'Alpha量价')
    search.dispatchEvent(new Event('input', { bubbles: true }))
  })
  expect(container.textContent).toContain('Alpha012 高开偏离×收盘偏离')
  expect(container.textContent).not.toContain('5日动量')
})
