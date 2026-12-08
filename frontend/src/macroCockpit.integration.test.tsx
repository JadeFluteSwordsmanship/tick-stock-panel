// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { beforeAll, expect, it } from 'vitest'

const series = {
  CN_M1_YOY: { id: 'CN_M1_YOY', label: 'M1 同比', unit: 'pct', freq: 'monthly', change_kind: 'diff',
    group: 'cn_macro', points: [['2026-09-30', 4.0], ['2026-10-31', 4.4]], last: 4.4,
    last_date: '2026-10-31', delta: 0.4, delta_label: '近3月', stale_days: 25, stale: false,
    source: 'WeStock', announce_date: '2026-11-13' },
  USCN10_SPREAD: { id: 'USCN10_SPREAD', label: '中美 10Y 国债利差', unit: 'pct', freq: 'daily',
    change_kind: 'diff_bp', group: 'cn_rates', points: [['2026-12-03', 3.5], ['2026-12-04', 3.45]],
    last: 3.45, last_date: '2026-12-04', delta: -8.35, delta_label: '近20个交易日',
    stale_days: 4, stale: false, source: '派生 (FRED × WeStock)', announce_date: null },
}
const modules = [
  { n: '02', title: '全球流动性与汇率', note: '美元强弱', charts: [{ title: '美元与汇率', ids: ['USCN10_SPREAD'], rebased: true, note: '' }],
    tables: [{ title: '关键读数', ids: ['CN_M1_YOY'] }], footnote: '口径说明 02' },
  { n: '03', title: '商品与避险资产', note: '黄金原油', charts: [], tables: [], footnote: '口径说明 03' },
  { n: '04', title: '美国经济基本面', note: '增长就业通胀', charts: [], tables: [], footnote: '口径说明 04' },
  { n: '05', title: '中国宏观与A股映射', note: '国内信用', charts: [], tables: [{ title: '关键读数', ids: ['CN_M1_YOY'] }], footnote: '口径说明 05' },
]
const local = {
  as_of: '2026-12-07',
  indices: [{ id: '000001.SH', label: '上证综指', points: [['2026-12-04', 3600], ['2026-12-07', 3600.62]], last: 3600.62, delta: -1.64 }],
  amount: { points: [['2026-12-04', 20400.89], ['2026-12-07', 15851.22]], last: 15851.22 },
  sectors: { leaders: [{ name: '银行', ret: 0.71, n: 42 }], laggards: [{ name: '光伏设备', ret: -19.98, n: 71 }],
    count: 90, window: '2026-11-09 ~ 2026-12-07' },
  missing: ['融资余额：本地无两融历史表，未接入'],
}
const snap = {
  as_of: '2026-12-07', generated_at: '2026-12-07T22:00:00', groups: {},
  cards: [{ id: 'DXY', label: '美元指数 DXY', value: 104.94, date: '2026-12-04', delta: 2.6, delta_label: '近20个交易日',
    points: [['2026-11-09', 101.66], ['2026-12-04', 104.94]], source: 'WeStock', stale: false }],
  series, modules, local,
  status: { sources: [], errors: [], note: 'note', series_count: 66, refreshing: false },
  rules: { headline: '测试总览', coverage: '数据覆盖说明', changes: [], drivers: [],
    notes: [{ id: 'spread_crossover', label: '中美 2Y / 10Y 利差相对关系',
      text: '共同日期内 2Y 利差上行更多', assumption: '短端政策预期分化主导', evidence: ['USCN2_SPREAD'] }],
    a_share: { beneficiaries: [], pressured: [], pricing: [], caveat: 'caveat' }, window_note: 'w' },
  ai: null,
  module_facts: {
    '05': { scope: 'module', n: '05', title: '中国宏观与A股映射', as_of: '2026-12-07',
      coverage: '2 条可用序列', headline: '模块规则总览',
      insights: [{ id: 'spread_crossover', label: '中美利差', text: '两端相对高低反转',
        assumption: '短端政策预期分化主导', evidence: [] }], readings: [], caveat: '模块口径' },
  },
}
const aiConfig = {
  provider: 'openai_compat', protocol: 'chat_completions', base_url: 'https://example/v1',
  configured: true, primary_model: 'hy4', fallback_models: ['hy4-flash'],
  chain: ['hy4', 'hy4-flash'], timeout_s: 25, reasoning_effort: 'none', supports_model_override: true,
  config_path: 'data/macro/ai_config.json', secrets_path: 'data/user_data/secrets.json',
  howto: ['主模型在设置里配置', '备用模型在本栏目填写'],
}

beforeAll(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  ;(window as any).__TSP_EXT__ = {
    api: { extensionRequest: async (_id: string, path: string) => {
      if (path === 'ai-config') return aiConfig
      if (path === 'explain') return { ai_generated: false, error: 'x' }
      return snap
    } },
    QK: {}, cn: () => '', format: {},
  }
})

it('renders the five-module cockpit page from the managed extension bundle', async () => {
  const { MacroCockpit } = await import('../macro-cockpit/frontend/src/MacroCockpit')
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  await act(async () => { root.render(<MacroCockpit />) })
  await act(async () => { await Promise.resolve() })
  const text = host.textContent ?? ''
  expect(text).toContain('全球宏观驾驶舱')
  expect(text).toContain('66 条序列 / 5 个模块')
  expect(text).toContain('快照落盘 2026-12-07 22:00:00')
  expect(text).toContain('宏观速览')
  expect(text).toContain('美国货币政策与利率')
  expect(text).toContain('全球流动性与汇率')
  expect(text).toContain('商品与避险资产')
  expect(text).toContain('美国经济基本面')
  expect(text).toContain('中国宏观与A股映射')
  expect(text).toContain('美元指数 DXY')
  // 二期读数表：公告日与来源必须可见，缺数据不隐藏
  expect(text).toContain('M1 同比')
  expect(text).toContain('2026-11-13')
  expect(text).toContain('口径说明 05')
  // A股内部结构
  expect(text).toContain('A股内部结构')
  expect(text).toContain('上证综指')
  expect(text).toContain('全A成交额')
  expect(text).toContain('行业相对强弱')
  expect(text).toContain('光伏设备')
  expect(text).toContain('融资余额：本地无两融历史表，未接入')
  // 三期：坐标轴/单位、时间范围缩放、AI 配置栏目、模块级 AI 解读、结构性观察
  expect(text).toContain('纵轴 · 起点=100')
  expect(text).toContain('纵轴 · 数值')
  expect(text).toContain('横轴 · 日期')
  expect(text).toContain('时间范围')
  expect(text).toContain('1 年')
  expect(text).toContain('窗口 30 天')
  expect(text).toContain('纵轴 指数点')
  expect(text).toContain('AI 解读配置')
  expect(text).toContain('配置方法')
  expect(text).toContain('hy4 → hy4-flash')
  expect(text).toContain('结构性观察 · 隐含假设与归因边界')
  expect(text).toContain('短端政策预期分化主导')
  expect(text).toContain('AI 解读 · 本模块')
  expect(text).toContain('生成本模块 AI 解读')
  expect(text).toContain('模块规则总览')
  await act(async () => root.unmount())
  host.remove()
})
