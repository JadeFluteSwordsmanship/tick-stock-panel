// @vitest-environment jsdom
/** 合成研究页: 成员候选、参数提交、样本外结果渲染与记录删除。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { FactorSynthesis } from './FactorSynthesis'

const mocks = vi.hoisted(() => ({
  library: vi.fn(),
  runs: vi.fn(),
  run: vi.fn(),
  job: vi.fn(),
  detail: vi.fn(),
  remove: vi.fn(),
  candidates: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  api: {
    factorLibrary: mocks.library,
    factorSynthesisRuns: mocks.runs,
    factorSynthesisRun: mocks.run,
    factorSynthesisJob: mocks.job,
    factorSynthesisRunDetail: mocks.detail,
    factorSynthesisDelete: mocks.remove,
    researchCandidates: mocks.candidates,
  },
}))
vi.mock('@/components/Toast', () => ({ toast: vi.fn() }))

const base = { id: 'momentum_5d', label: '5日动量', group: '动量', kind: 'base', archived: false }
const custom = { id: 'uf_alpha070', label: 'GTJA070 成交额6日波动', group: '经典量价', kind: 'custom', archived: false }
const archived = { id: 'uf_rank_open', label: '中间·开盘价排名', group: 'Alpha中间量', kind: 'custom', archived: true }
const synthesis = { id: 'cf_ml_old', label: '旧合成', group: '合成因子', kind: 'synthesis', archived: false }

const DONE = {
  id: 'j1',
  status: 'done',
  progress: 100,
  message: '完成',
  error: null,
  result: {
    id: 'cf_ml_new',
    label: '量价合成',
    model: 'ridge',
    model_impl: 'sklearn.Ridge',
    members: ['uf_alpha070', 'momentum_5d'],
    version: 1,
    created_at: '2026-12-03T23:00:00',
    date_range: { start: '2025-01-01', end: '2026-12-03' },
    n_folds: 3,
    metrics: {
      synthesis: { ic_mean: 0.0412, ic_std: 0.12, ir: 0.343, ic_win_rate: 0.6, n_dates: 120 },
      baseline: { ic_mean: 0.0188, ic_std: 0.13, ir: 0.144, ic_win_rate: 0.55, n_dates: 120 },
      n_folds: 3,
      n_oos_rows: 620000,
      ic_lift: 0.0224,
    },
    registered: { id: 'cf_ml_new', version: 1, ok: true },
  },
}

const container = document.createElement('div')
document.body.appendChild(container)
let root: Root
let qc: QueryClient
const tick = () => new Promise(resolve => setTimeout(resolve, 0))

async function render(onInspect = vi.fn(), initialMembers?: string[]) {
  await act(async () => {
    root.render(
      <QueryClientProvider client={qc}>
        <FactorSynthesis onInspect={onInspect} initialMembers={initialMembers} />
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

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  root = createRoot(container)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  mocks.library.mockReset().mockResolvedValue({ factors: [base, custom, archived, synthesis] })
  mocks.runs.mockReset().mockResolvedValue({ runs: [] })
  mocks.run.mockReset().mockResolvedValue({ job_id: 'j1', status: 'queued' })
  mocks.job.mockReset().mockResolvedValue({ id: 'j1', status: 'queued', progress: 5, message: '加载因子面板', result: null, error: null })
  mocks.detail.mockReset().mockResolvedValue({ ...DONE.result, config: {}, folds: [] })
  mocks.remove.mockReset().mockResolvedValue({ ok: true, id: 'cf_ml_new' })
  mocks.candidates.mockReset().mockResolvedValue({ items: [] })
})
afterEach(() => { act(() => root.unmount()); qc.clear(); container.innerHTML = '' })

it('候选包含自定义因子，排除归档与合成因子', async () => {
  await render()
  const text = container.textContent ?? ''
  expect(text).toContain('GTJA070 成交额6日波动')
  expect(text).toContain('5日动量')
  expect(text).not.toContain('中间·开盘价排名')
  expect(text).not.toContain('旧合成')
  expect(text).toContain('Ridge 线性')
  expect(text).toContain('Boosting')
})

it('选成员并填名称后提交完整参数', async () => {
  await render()
  await act(async () => { button('GTJA070 成交额6日波动').click() })
  await act(async () => { button('5日动量').click() })
  expect(button('运行合成并注册因子').disabled).toBe(true)
  await act(async () => {
    const input = container.querySelector('input[placeholder="例如 量价低波合成"]') as HTMLInputElement
    setInput(input, '量价合成')
  })
  expect(button('运行合成并注册因子').disabled).toBe(false)
  await act(async () => { button('运行合成并注册因子').click() })
  await act(async () => { await tick() })
  expect(mocks.run).toHaveBeenCalledWith(expect.objectContaining({
    label: '量价合成',
    members: ['uf_alpha070', 'momentum_5d'],
    model: 'ridge',
    holding_days: 5,
    train_window: 120,
  }))
})

it('任务完成后展示样本外 IC 与对照组，并可跳转发现页', async () => {
  const onInspect = vi.fn()
  mocks.job.mockResolvedValue(DONE)
  mocks.run.mockResolvedValue({ job_id: 'j1', status: 'queued' })
  await render(onInspect)
  // 触发一次任务以生成 jobId, 再让轮询拿到 done
  await act(async () => { button('GTJA070 成交额6日波动').click() })
  await act(async () => { button('5日动量').click() })
  await act(async () => {
    const input = container.querySelector('input[placeholder="例如 量价低波合成"]') as HTMLInputElement
    setInput(input, '量价合成')
  })
  await act(async () => { button('运行合成并注册因子').click() })
  await act(async () => { await tick(); await tick() })
  const text = container.textContent ?? ''
  expect(text).toContain('合成 OOS RankIC')
  expect(text).toContain('0.0412')
  expect(text).toContain('0.0188')
  expect(text).toContain('cf_ml_new')
  expect(text).toContain('去「发现」页检验')
  await act(async () => { button('去「发现」页检验').click() })
  expect(onInspect).toHaveBeenCalledWith('cf_ml_new')
})

it('历史记录可删除合成因子', async () => {
  mocks.runs.mockResolvedValue({ runs: [DONE.result] })
  await render()
  const text = container.textContent ?? ''
  expect(text).toContain('cf_ml_new')
  await act(async () => {
    const trash = container.querySelector('button[aria-label="删除 cf_ml_new"]') as HTMLButtonElement
    trash.click()
  })
  await act(async () => { await tick() })
  expect(mocks.remove).toHaveBeenCalledWith('cf_ml_new', false)
})

it('历史记录可直接展示样本外指标与 fold 明细', async () => {
  mocks.runs.mockResolvedValue({
    runs: [{
      ...DONE.result,
      models_available: 3,
      models_total: 3,
    }],
  })
  mocks.detail.mockResolvedValue({
    ...DONE.result,
    models_available: 3,
    models_total: 3,
    config: { model: 'ridge' },
    folds: [{
      index: 0,
      train_start: '2025-01-01',
      train_end: '2025-12-31',
      oos_start: '2026-01-05',
      oos_end: '2026-03-31',
      model_file: 'models/fold0.joblib',
      train_rows: 500000,
      oos_rows: 120000,
      ic_mean: 0.0412,
      baseline_ic_mean: 0.0188,
    }],
  })
  await render()
  await act(async () => { button('cf_ml_new').click() })
  await act(async () => { await tick(); await tick() })
  const text = container.textContent ?? ''
  expect(text).toContain('合成 OOS RankIC')
  expect(text).toContain('0.0412')
  expect(text).toContain('2026-01-05')
})

it('跨机器模型缺失时明确告警，非法 id 禁止启动', async () => {
  mocks.runs.mockResolvedValue({
    runs: [{ ...DONE.result, models_available: 0, models_total: 3 }],
  })
  await render()
  await act(async () => { button('cf_ml_new').click() })
  await act(async () => { await tick() })
  expect(container.textContent).toContain('请在本机重新运行合成')
  await act(async () => { button('GTJA070 成交额6日波动').click() })
  await act(async () => { button('5日动量').click() })
  await act(async () => {
    setInput(container.querySelector('input[placeholder="例如 量价低波合成"]') as HTMLInputElement, '量价合成')
    setInput(container.querySelector('input[placeholder="cf_ml_xxxxxx"]') as HTMLInputElement, 'wrong_id')
  })
  expect(button('运行合成并注册因子').disabled).toBe(true)
  expect(container.textContent).toContain('因子 id 需匹配')
})

it('「候选方案」来源只显示挖掘过的因子并可一键加入成员', async () => {
  mocks.candidates.mockResolvedValue({ items: [
    {
      id: 'c1', kind: 'factor', name: 'GTJA070 检验', source_id: 'uf_alpha070',
      config: {}, metrics: { ic_mean: 0.0412, ir: 0.33 }, data_as_of: null,
      status: 'validated', created_at: '', updated_at: '',
    },
    {
      id: 'c2', kind: 'strategy', name: '策略候选占位', source_id: 'ignored',
      config: {}, metrics: {}, data_as_of: null,
      status: 'pending', created_at: '', updated_at: '',
    },
  ] })
  await render()
  await act(async () => { button('候选方案').click() })
  const text = container.textContent ?? ''
  expect(text).toContain('GTJA070 成交额6日波动')
  expect(text).not.toContain('5日动量')
  expect(text).toContain('候选 · 已验证')
  expect(text).toContain('IC +0.0412')
  await act(async () => { button('按 |IC| 加入候选方案因子').click() })
  expect(container.textContent).toContain('已选 1/8 个成员')
})

it('候选方案跳转预填成员会过滤掉已归档 / 不存在的 id', async () => {
  await render(vi.fn(), ['uf_alpha070', 'momentum_5d', 'uf_rank_open', 'ghost_id'])
  expect(container.textContent).toContain('已选 2/8 个成员')
  expect((container.querySelector('input[placeholder="例如 量价低波合成"]') as HTMLInputElement).value)
    .toBe('候选方案合成')
  expect(container.textContent).not.toContain('ghost_id')
})
