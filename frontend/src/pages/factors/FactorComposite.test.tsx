// @vitest-environment jsdom
/**
 * 因子组合候选列表回归:
 * - 自定义因子可选、归档/复合/合成因子不作为新组合输入
 * - 「候选方案」作为一等筛选来源, 支持按 IC/IR 排序与批量等权加入
 * - 候选方案对话框跳转过来的预置成员会按注册表过滤
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ResearchCandidate, ResearchCandidateStatus } from '@/lib/api'
import { FactorComposite } from './FactorComposite'

const mocks = vi.hoisted(() => ({
  library: vi.fn(),
  create: vi.fn(),
  candidates: vi.fn(),
}))
vi.mock('@/lib/api', () => ({
  api: {
    factorLibrary: mocks.library,
    factorCompositeCreate: mocks.create,
    researchCandidates: mocks.candidates,
  },
}))
vi.mock('@/components/Toast', () => ({ toast: vi.fn() }))

const base = { id: 'momentum_5d', label: '5日动量', group: '动量', kind: 'base' }
const custom = { id: 'uf_alpha012', label: 'Alpha012 高开偏离×收盘偏离', group: 'Alpha量价', kind: 'custom', status: 'draft' }
const custom2 = { id: 'uf_alpha005', label: 'Alpha005', group: 'Alpha量价', kind: 'custom', status: 'draft' }
const archived = { id: 'uf_vwap_proxy', label: 'VWAP 代理', group: 'Alpha中间量', kind: 'custom', status: 'draft', archived: true }
const composite = { id: 'cf_old', label: '旧组合', group: '组合', kind: 'composite' }
const synthesis = { id: 'cf_ml_old', label: '旧ML合成', group: '合成因子', kind: 'synthesis' }
const LIBRARY = [base, custom, custom2, archived, composite, synthesis]

function candidate(
  sourceId: string,
  name: string,
  icMean: number,
  status: ResearchCandidateStatus = 'pending',
): ResearchCandidate {
  return {
    id: `c_${sourceId}`,
    kind: 'factor',
    name,
    source_id: sourceId,
    config: {},
    metrics: { ic_mean: icMean, ir: icMean * 10 },
    data_as_of: '2026-11-28',
    status,
    created_at: '2026-12-01T00:00:00',
    updated_at: '2026-12-01T00:00:00',
  }
}

const container = document.createElement('div')
document.body.appendChild(container)
let root: Root
let qc: QueryClient
const tick = () => new Promise(resolve => setTimeout(resolve, 0))

async function render(props: { initialMembers?: string[]; onOpenSynthesis?: () => void } = {}) {
  await act(async () => {
    root.render(
      <QueryClientProvider client={qc}>
        <FactorComposite {...props} />
      </QueryClientProvider>,
    )
  })
  await act(async () => { await tick(); await tick() })
}

function button(text: string): HTMLButtonElement {
  const found = [...container.querySelectorAll('button')].find(b => b.textContent?.includes(text))
  if (!found) throw new Error(`按钮未找到: ${text}`)
  return found as HTMLButtonElement
}

function setInput(element: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  setter.call(element, value)
  element.dispatchEvent(new Event('input', { bubbles: true }))
}

function setSelect(element: HTMLSelectElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!
  setter.call(element, value)
  element.dispatchEvent(new Event('change', { bubbles: true }))
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  root = createRoot(container)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  mocks.library.mockReset().mockResolvedValue({ factors: LIBRARY })
  mocks.create.mockReset().mockResolvedValue({ ok: true, id: 'cf_new', version: 1 })
  mocks.candidates.mockReset().mockResolvedValue({ items: [] })
})
afterEach(() => { act(() => root.unmount()); qc.clear(); container.innerHTML = '' })

it('自定义因子出现在候选里，归档 / 复合 / 合成因子不出现', async () => {
  await render()
  const text = container.textContent ?? ''
  expect(text).toContain('5日动量')
  expect(text).toContain('Alpha012 高开偏离×收盘偏离')
  expect(text).toContain('自定义 · 草稿')
  expect(text).not.toContain('VWAP 代理')
  expect(text).not.toContain('旧组合')
  expect(text).not.toContain('旧ML合成')
})

it('选中两个因子后可以注册复合因子', async () => {
  await render()
  await act(async () => { button('Alpha012 高开偏离×收盘偏离').click() })
  await act(async () => { button('5日动量').click() })
  expect(button('注册复合因子').disabled).toBe(true) // 名称必填
  await act(async () => {
    setInput(container.querySelector('input[placeholder="组合名称 (必填)"]') as HTMLInputElement, '我的组合')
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
  await act(async () => {
    setInput(container.querySelector('input[placeholder="搜索因子加入组合"]') as HTMLInputElement, 'Alpha量价')
  })
  expect(container.textContent).toContain('Alpha012 高开偏离×收盘偏离')
  expect(container.textContent).not.toContain('5日动量')
})

it('「候选方案」来源只显示挖掘出的因子, 并显示 IC / 状态', async () => {
  mocks.candidates.mockResolvedValue({ items: [
    candidate('uf_alpha012', 'Alpha012 检验', 0.0315),
    candidate('momentum_5d', '动量检验', 0.0477, 'validated'),
    { ...candidate('turnover_rate', '策略候选占位', 0), kind: 'strategy' } as ResearchCandidate,
  ] })
  await render()
  // 默认「全部」也把候选方案中的因子置顶
  expect(container.textContent).toContain('候选 · 已验证')
  expect(container.textContent).toContain('IC +0.0477')

  await act(async () => { button('候选方案').click() })
  const text = container.textContent ?? ''
  expect(text).toContain('5日动量')
  expect(text).toContain('Alpha012 高开偏离×收盘偏离')
  expect(text).not.toContain('Alpha005') // 不在候选方案里
  expect(text).toContain('当前显示 2 个因子')

  // 状态筛选: 只看已验证
  await act(async () => {
    setSelect(container.querySelector('select[aria-label="候选状态筛选"]') as HTMLSelectElement, 'validated')
  })
  expect(container.textContent).toContain('5日动量')
  expect(container.textContent).not.toContain('Alpha012 高开偏离×收盘偏离')
})

it('一键按 |IC| 加入候选方案因子后可直接等权注册', async () => {
  mocks.candidates.mockResolvedValue({ items: [
    candidate('momentum_5d', '动量检验', 0.0477, 'validated'),
    candidate('uf_alpha005', 'Alpha005 检验', 0.0320),
    candidate('uf_alpha012', 'Alpha012 检验', 0.0315),
    candidate('uf_vwap_proxy', '已归档中间量', 0.0999),
  ] })
  await render()
  await act(async () => { button('按 |IC| 加入候选方案因子').click() })
  expect(container.textContent).toContain('已选 3/8 个成员')
  await act(async () => {
    setInput(container.querySelector('input[placeholder="组合名称 (必填)"]') as HTMLInputElement, '我的组合')
  })
  await act(async () => { button('注册复合因子').click() })
  await act(async () => { await tick() })
  expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({
    label: '我的组合',
    members: { momentum_5d: 1, uf_alpha005: 1, uf_alpha012: 1 },
  }))
})

it('候选方案跳转预填成员时过滤掉已归档 / 不存在的 id', async () => {
  mocks.candidates.mockResolvedValue({ items: [
    candidate('momentum_5d', '动量检验', 0.0477),
    candidate('uf_alpha012', 'Alpha012 检验', 0.0315),
  ] })
  await render({ initialMembers: ['momentum_5d', 'uf_alpha012', 'uf_vwap_proxy', 'ghost_id'] })
  expect(container.textContent).toContain('已选 2/8 个成员')
  expect((container.querySelector('input[placeholder="组合名称 (必填)"]') as HTMLInputElement).value)
    .toBe('候选方案等权组合')
  expect(container.textContent).not.toContain('ghost_id')
})
