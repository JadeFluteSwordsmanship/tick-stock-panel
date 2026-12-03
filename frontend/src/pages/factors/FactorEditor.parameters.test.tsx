// @vitest-environment jsdom
/** 因子参数化回归: 从因子库载入参数 → 界面改数值 → 校验/试算/保存均带新参数。
 *  重点验证「改 60→80 / 35→45 在参数框完成」, 不需要改公式源码或手动重新注册。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { FactorEditor } from './FactorEditor'

const mocks = vi.hoisted(() => ({
  library: vi.fn(), columns: vi.fn(), validate: vi.fn(),
  trial: vi.fn(), create: vi.fn(), update: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  api: {
    factorLibrary: mocks.library,
    factorColumns: mocks.columns,
    factorValidate: mocks.validate,
    factorTrial: mocks.trial,
    factorCustomCreate: mocks.create,
    factorCustomUpdate: mocks.update,
  },
}))
vi.mock('@/components/Toast', () => ({ toast: vi.fn() }))

const ITEM = {
  id: 'uf_custom400', label: 'Custom400 形态打分', group: '形态', kind: 'custom' as const,
  version: 1, formula: 'hhv = ctx.col("close").rolling_max(window_size=n_peak).over("symbol")',
  lang: 'python' as const, parameters: { n_peak: 60, center_len: 35 },
  description: '原始设计说明', direction: 'high' as const, unit: 'none',
  warmup_bars: 61, pit: false, asset_types: ['stock'], stability: 'experimental' as const,
  status: 'draft' as const, archived: false, scale_free: true, dependencies: [],
}

const container = document.createElement('div')
document.body.appendChild(container)
let root: Root
let qc: QueryClient

const tick = () => new Promise(resolve => setTimeout(resolve, 0))

async function renderEditor() {
  await act(async () => {
    root.render(
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><QueryClientProvider client={qc}>
        <FactorEditor editId="uf_custom400" />
      </QueryClientProvider></MemoryRouter>,
    )
  })
  await act(async () => { await tick() })
}

function button(text: string): HTMLButtonElement {
  const found = [...container.querySelectorAll('button')].find(b => b.textContent?.includes(text))
  if (!found) throw new Error(`按钮未找到: ${text}`)
  return found as HTMLButtonElement
}

function input(label: string): HTMLInputElement {
  const found = container.querySelector(`[aria-label="${label}"]`)
  if (!found) throw new Error(`输入框未找到: ${label}`)
  return found as HTMLInputElement
}

/** React 受控 input: 必须用原生 setter 再派发 input 事件才会触发 onChange。 */
function setInputValue(el: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  setter.call(el, value)
  el.dispatchEvent(new Event('input', { bubbles: true }))
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  root = createRoot(container)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  mocks.library.mockReset().mockResolvedValue({ factors: [ITEM] })
  mocks.columns.mockReset().mockResolvedValue({ columns: [] })
  mocks.validate.mockReset().mockResolvedValue({
    ok: true, errors: [], dependencies: ['close'], referenced_factors: [],
    warmup_bars: 81, cross_sectional: false,
  })
  mocks.trial.mockReset().mockResolvedValue({
    ok: true, n_dates: 40, null_ratio: 0.1, ic_mean: 0.02, ic_std: 0.1,
    ir: 0.2, ic_win_rate: 0.55, ic_series: [], t_newey_west: 1.2,
  })
  mocks.create.mockReset().mockResolvedValue({ ok: true, id: 'uf_x', version: 1 })
  mocks.update.mockReset().mockResolvedValue({ ok: true, id: 'uf_custom400', version: 2, status: 'draft' })
})
afterEach(() => { act(() => root.unmount()); qc.clear(); container.innerHTML = '' })

describe('FactorEditor 参数表', () => {
  it('载入已有因子的语言/参数/描述，改参数后全流程携带新值', async () => {
    await renderEditor()

    expect(input('参数 1 名称').value).toBe('n_peak')
    expect(input('参数 1 值').value).toBe('60')
    expect(input('参数 2 名称').value).toBe('center_len')
    expect(input('参数 2 值').value).toBe('35')
    expect((container.querySelector('[aria-label="公式语言"]') as HTMLSelectElement).value).toBe('python')
    expect((container.querySelector('[aria-label="公式语言"]') as HTMLSelectElement).disabled).toBe(true)
    expect(container.textContent).toContain('参数名（公式中引用）')
    // 回归: 参数行必须是显式 grid, 否则 w-full 会把名称列压成一条看不见的窄缝
    expect(input('参数 1 名称').parentElement?.className).toContain('grid-cols-[')

    // 60 → 80、35 → 45: 只改参数框, 公式文本不动
    const formulaBefore = (container.querySelector('textarea') as HTMLTextAreaElement).value
    await act(async () => { setInputValue(input('参数 1 值'), '80') })
    await act(async () => { setInputValue(input('参数 2 值'), '45') })
    expect((container.querySelector('textarea') as HTMLTextAreaElement).value).toBe(formulaBefore)

    const changed = { n_peak: 80, center_len: 45 }
    await act(async () => { button('校验').click() })
    await act(async () => { await tick() })
    expect(mocks.validate).toHaveBeenCalledWith(formulaBefore, { lang: 'python', parameters: changed })

    await act(async () => { button('试算 40 日').click() })
    await act(async () => { await tick() })
    expect(mocks.trial).toHaveBeenCalledWith(expect.objectContaining({ lang: 'python', parameters: changed }))

    // 参数变化被识别为定义变更 → 保存新版本 (回草稿)
    expect(button('保存新版本').textContent).toContain('保存新版本')
    await act(async () => { button('保存新版本').click() })
    await act(async () => { await tick() })
    expect(mocks.update).toHaveBeenCalledWith('uf_custom400', expect.objectContaining({
      parameters: changed,
      formula: formulaBefore,
      description: '原始设计说明',
    }))

    // 保存后编辑态同步, 不再误报「未保存的定义变更」
    expect([...container.querySelectorAll('button')].some(b => b.textContent?.includes('保存元数据'))).toBe(true)
  })

  it('后端按字母序返回参数时，常用的 n_peak / center_len 仍置顶可见', async () => {
    // 复刻 /api/factors 的实际返回顺序 (FactorSpec.parameters 是 sorted tuple)
    mocks.library.mockResolvedValue({ factors: [{ ...ITEM, parameters: {
      center_atrr: 0.5, center_depth: 0.6, center_len: 35, center_volr: 0.5,
      n_peak: 60, rally_high: 2, width_len: 10, w_depth: 0.25,
    } }] })
    await renderEditor()
    expect(input('参数 1 名称').value).toBe('n_peak')
    expect(input('参数 1 值').value).toBe('60')
    expect(input('参数 2 名称').value).toBe('center_len')
    expect(input('参数 2 值').value).toBe('35')
    expect(input('参数 3 名称').value).toBe('width_len')
    expect(input('参数 4 名称').value).toBe('center_depth')
    expect(input('参数 5 名称').value).toBe('center_atrr')
  })

  it('非法参数名前端拦截, 不发请求', async () => {
    await renderEditor()
    await act(async () => { setInputValue(input('参数 1 名称'), '1bad') })
    await act(async () => { button('校验').click() })
    await act(async () => { await tick() })
    expect(mocks.validate).not.toHaveBeenCalled()
    expect(container.textContent).toContain('参数名「1bad」非法')
    expect(mocks.validate.mock.calls).toHaveLength(0)
  })

  it('未改参数时只保存元数据', async () => {
    await renderEditor()
    await act(async () => { button('校验').click() })
    await act(async () => { await tick() })
    await act(async () => { button('试算 40 日').click() })
    await act(async () => { await tick() })
    expect([...container.querySelectorAll('button')].some(b => b.textContent?.includes('保存元数据'))).toBe(true)
  })
})
