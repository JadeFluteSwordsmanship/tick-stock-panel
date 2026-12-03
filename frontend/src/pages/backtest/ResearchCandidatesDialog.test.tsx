// @vitest-environment jsdom
/** 候选方案对话框: 多选因子 → 一键等权组合 / 送合成研究。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ResearchCandidate } from '@/lib/api'
import { ResearchCandidatesDialog } from './ResearchCandidatesDialog'

const mocks = vi.hoisted(() => ({
  candidates: vi.fn(),
  strategies: vi.fn(),
  factorColumns: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
  strategyGet: vi.fn(),
  patchConfig: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  api: {
    researchCandidates: mocks.candidates,
    strategyList: mocks.strategies,
    factorColumns: mocks.factorColumns,
    researchCandidateUpdate: mocks.update,
    researchCandidateDelete: mocks.remove,
    strategyGet: mocks.strategyGet,
    strategyPatchConfig: mocks.patchConfig,
  },
}))
vi.mock('@/components/Toast', () => ({ toast: vi.fn() }))

function candidate(
  id: string,
  sourceId: string,
  name: string,
  kind: ResearchCandidate['kind'] = 'factor',
): ResearchCandidate {
  return {
    id,
    kind,
    name,
    source_id: sourceId,
    config: {},
    metrics: kind === 'factor' ? { ic_mean: 0.0412, ir: 0.33 } : { total_return: 0.1 },
    data_as_of: null,
    status: 'pending',
    created_at: '',
    updated_at: '',
  }
}

const ITEMS = [
  candidate('c1', 'uf_a', '候选A'),
  candidate('c2', 'uf_b', '候选B'),
  candidate('c3', 'uf_a', '候选A 另一次检验'),
  candidate('c4', 'ghost_id', '已从因子库删除'),
  candidate('c5', 'strategy_x', '策略候选', 'strategy'),
]

const container = document.createElement('div')
document.body.appendChild(container)
let root: Root
let qc: QueryClient
const tick = () => new Promise(resolve => setTimeout(resolve, 0))

async function render(onEqualWeightCombine = vi.fn(), onOpenSynthesis = vi.fn()) {
  await act(async () => {
    root.render(
      <QueryClientProvider client={qc}>
        <ResearchCandidatesDialog
          onClose={vi.fn()}
          onEqualWeightCombine={onEqualWeightCombine}
          onOpenSynthesis={onOpenSynthesis}
        />
      </QueryClientProvider>,
    )
  })
  await act(async () => { await tick(); await tick() })
  return { onEqualWeightCombine, onOpenSynthesis }
}

function button(text: string): HTMLButtonElement {
  const found = [...container.querySelectorAll('button')].find(b => b.textContent?.includes(text))
  if (!found) throw new Error(`按钮未找到: ${text}`)
  return found as HTMLButtonElement
}

function checkbox(label: string): HTMLInputElement {
  const found = container.querySelector(`input[aria-label="${label}"]`) as HTMLInputElement | null
  if (!found) throw new Error(`勾选框未找到: ${label}`)
  return found
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  root = createRoot(container)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  mocks.candidates.mockReset().mockResolvedValue({ items: ITEMS })
  mocks.strategies.mockReset().mockResolvedValue({ strategies: [] })
  mocks.factorColumns.mockReset().mockResolvedValue({
    columns: [{ id: 'uf_a' }, { id: 'uf_b' }, { id: 'base_c' }],
  })
  mocks.update.mockReset().mockResolvedValue({})
  mocks.remove.mockReset().mockResolvedValue({ ok: true })
  mocks.strategyGet.mockReset().mockResolvedValue({ scoring: {}, scoring_directions: {}, name: '' })
  mocks.patchConfig.mockReset().mockResolvedValue({})
})
afterEach(() => { act(() => root.unmount()); qc.clear(); container.innerHTML = '' })

it('只有仍在因子库中的因子候选可勾选；策略候选不出现勾选框', async () => {
  await render()
  expect(checkbox('选择因子 候选A')).toBeTruthy()
  expect(checkbox('选择因子 已从因子库删除').disabled).toBe(true)
  expect(container.querySelector('input[aria-label="选择因子 策略候选"]')).toBeNull()
  expect(button('等权组合').disabled).toBe(true)
})

it('勾选两个因子后等权组合 / 送合成研究都拿到去重后的 source_id', async () => {
  const handlers = await render()
  await act(async () => { checkbox('选择因子 候选A').click() })
  expect(button('等权组合').disabled).toBe(true) // 至少 2 个
  await act(async () => { checkbox('选择因子 候选B').click() })
  expect(button('等权组合').disabled).toBe(false)
  await act(async () => { button('等权组合').click() })
  expect(handlers.onEqualWeightCombine).toHaveBeenCalledWith(['uf_a', 'uf_b'])
  await act(async () => { button('送合成研究').click() })
  expect(handlers.onOpenSynthesis).toHaveBeenCalledWith(['uf_a', 'uf_b'])
})

it('全选可见因子按 source_id 去重且不选中已删除的因子', async () => {
  const handlers = await render()
  await act(async () => { button('全选可见因子').click() })
  expect(container.textContent).toContain('已勾选')
  expect(button('等权组合').disabled).toBe(false)
  await act(async () => { button('等权组合').click() })
  expect(handlers.onEqualWeightCombine).toHaveBeenCalledWith(['uf_a', 'uf_b'])
})
