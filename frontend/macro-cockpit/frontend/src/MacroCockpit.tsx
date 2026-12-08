import React, { useCallback, useEffect, useRef, useState } from 'react'
import { ctx } from './tsp'
import { AxisSparkline, LineChart, TimeRangeBar, seriesDomain, useTimeRange, type ChartSeries } from './charts'

const EXT = 'macro.cockpit'
const PRIMARY = 'hsl(var(--fg-primary))'
const SECOND = 'hsl(var(--fg-secondary))'
const MUTED = 'hsl(var(--fg-muted))'
const BORDER = 'hsl(var(--border))'
const SURFACE = 'hsl(var(--surface))'
const ACCENT = 'hsl(var(--accent))'
const BULL = 'hsl(var(--bull))'
const BEAR = 'hsl(var(--bear))'

const card: React.CSSProperties = { background: SURFACE, border: `1px solid ${BORDER}`, borderRadius: 12, padding: 16 }
const h2: React.CSSProperties = { fontSize: 15, fontWeight: 500, margin: 0, color: PRIMARY }
const small: React.CSSProperties = { fontSize: 11, lineHeight: 1.7, color: MUTED }

type Series = { id: string; label: string; unit: string; freq: string; change_kind: string; group: string; points: [string, number][]; last: number | null; last_date: string | null; delta: number | null; delta_label: string; stale_days: number | null; stale: boolean; source: string; announce_date: string | null }
type ChartSpec = { title: string; ids: string[]; rebased?: boolean; note?: string }
type TableSpec = { title: string; ids: string[] }
type ModuleSpec = { n: string; title: string; note: string; charts: ChartSpec[]; tables: TableSpec[]; footnote: string }
type LocalData = {
  as_of: string | null
  indices: { id: string; label: string; points: [string, number][]; last: number; delta: number | null }[]
  amount: { points: [string, number][]; last: number | null }
  sectors: { leaders: { name: string; ret: number; n: number }[]; laggards: { name: string; ret: number; n: number }[]; count: number; window?: string }
  missing: string[]
}
type Insight = { id: string; label: string; text: string; assumption?: string; evidence: string[] }
type ModuleFacts = {
  scope: string; n: string; title: string; as_of: string | null; coverage: string; headline: string
  insights: Insight[]; readings: Record<string, unknown>[]; caveat: string
}
type ModuleAiPayload = { headline: string; insights: { id: string; text: string }[]; caveat: string }
type AiPayload = {
  headline: string; changes: { id: string; text: string }[]; drivers: { tag: string; text: string }[]
  notes: { id: string; text: string }[]
  a_share: { beneficiaries: string[]; pressured: string[]; pricing: string[] }; risk: string
}
type NoteFacts = { id: string; label: string; text: string; assumption: string; evidence: string[] }
type Attempt = { model: string; ok: boolean; elapsed_s?: number; error?: string }
type AiConfig = {
  provider: string; protocol: string; base_url: string; configured: boolean; primary_model: string
  fallback_models: string[]; chain: string[]; timeout_s: number; reasoning_effort: string; supports_model_override: boolean
  config_path: string; secrets_path: string; howto: string[]; error?: string
}
type Snap = {
  as_of: string; generated_at: string
  groups: Record<string, { label: string; note: string }>
  cards: { id: string; label: string; value: number | null; date: string | null; delta: number | null; delta_label: string; points: [string, number][]; note?: string; source: string; stale: boolean }[]
  series: Record<string, Series>
  modules: ModuleSpec[]
  local: LocalData
  status: { sources: { id: string; label: string; ok: boolean }[]; errors: string[]; note: string; series_count?: number; refreshing?: boolean }
  rules: {
    headline: string; coverage?: string
    changes: { id: string; label: string; direction: string; delta: number | null; delta_text: string; window: string; z: number | null; driver: string; as_of: string; stale: boolean }[]
    notes: NoteFacts[]
    drivers: { tag: string; label: string; summary: string; evidence: string[] }[]
    a_share: { beneficiaries: string[]; pressured: string[]; pricing: string[]; caveat: string }
    window_note: string
  }
  ai: AiPayload | null
  module_facts?: Record<string, ModuleFacts>
  ai_modules?: Record<string, { payload: ModuleAiPayload; model?: string; generated_at?: string }>
}

function fmtDelta(delta: number | null | undefined, kind: string) {
  if (delta == null) return '—'
  const sign = delta >= 0 ? '+' : ''
  if (kind === 'diff_bp') return `${sign}${delta.toFixed(0)}bp`
  if (kind === 'pct_change') return `${sign}${delta.toFixed(2)}%`
  return `${sign}${delta.toFixed(2)}`
}
function color(delta: number | null | undefined) {
  if (delta == null) return MUTED
  return delta > 0 ? BULL : delta < 0 ? BEAR : SECOND
}

export function MacroCockpit() {
  const [snap, setSnap] = useState<Snap | null>(null)
  const [ai, setAi] = useState<AiPayload | null>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [aiBusy, setAiBusy] = useState(false)
  const [aiNote, setAiNote] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const [aiCfg, setAiCfg] = useState<AiConfig | null>(null)
  const [attempts, setAttempts] = useState<Attempt[]>([])
  const [moduleAi, setModuleAi] = useState<Record<string, ModuleAiPayload>>({})
  const [moduleBusy, setModuleBusy] = useState<Record<string, boolean>>({})
  const [moduleNote, setModuleNote] = useState<Record<string, string>>({})
  const alive = useRef(true)
  useEffect(() => () => { alive.current = false }, [])

  const load = useCallback(async (force = false) => {
    setBusy(true); setErr('')
    try {
      const d = await ctx.api.extensionRequest<Snap>(EXT, force ? 'refresh' : 'snapshot',
        { method: force ? 'POST' : 'GET', timeoutMs: 150000, quiet: true })
      if (!alive.current) return
      setSnap(d); setAi(d.ai ?? null); setRefreshing(!!d.status?.refreshing)
      const cached: Record<string, ModuleAiPayload> = {}
      for (const [n, v] of Object.entries(d.ai_modules ?? {})) cached[n] = v.payload
      setModuleAi(prev => ({ ...cached, ...prev }))
    } catch (e) {
      if (alive.current) setErr(e instanceof Error ? e.message : String(e))
    } finally { if (alive.current) setBusy(false) }
  }, [])
  const loadAiConfig = useCallback(async () => {
    try {
      const c = await ctx.api.extensionRequest<AiConfig>(EXT, 'ai-config', { quiet: true })
      if (alive.current) setAiCfg(c)
    } catch { /* 配置读取失败不影响规则解读展示 */ }
  }, [])
  useEffect(() => { void load(); void loadAiConfig() }, [load, loadAiConfig])
  // 后台刷新完成后自动换上新的落盘快照, 用户无需手动点刷新或切页
  useEffect(() => {
    if (!refreshing) return
    const timer = setInterval(async () => {
      try {
        const s = await ctx.api.extensionRequest<{ refreshing: boolean }>(EXT, 'status', { quiet: true })
        if (!alive.current) return
        if (!s.refreshing) { setRefreshing(false); void load(false) }
      } catch { /* 状态查询失败不影响已展示的快照 */ }
    }, 5000)
    return () => clearInterval(timer)
  }, [refreshing, load])

  const runAi = useCallback(async (force = false, scope?: 'module', n?: string) => {
    const isModule = scope === 'module' && !!n
    if (isModule) setModuleBusy(p => ({ ...p, [n!]: true }))
    else { setAiBusy(true); setAiNote('') }
    try {
      const r = await ctx.api.extensionRequest<{
        ai_generated: boolean; payload?: AiPayload | ModuleAiPayload; error?: string; attempts?: Attempt[]; model?: string
      }>(EXT, 'explain', {
        method: 'POST', body: JSON.stringify({ force, ...(isModule ? { scope, n } : {}) }),
        timeoutMs: 150000, quiet: true,
      })
      if (!alive.current) return
      const chain = (r.attempts ?? []).map(a => `${a.model}${a.ok ? ' ✓' : ` ✗ ${a.error ?? ''}`}`).join(' → ')
      if (r.ai_generated && r.payload) {
        if (isModule) {
          setModuleAi(p => ({ ...p, [n!]: r.payload as ModuleAiPayload }))
          setModuleNote(p => ({ ...p, [n!]: chain ? `模型链：${chain}` : `已缓存 · ${r.model ?? ''}` }))
        } else {
          setAi(r.payload as AiPayload); setAttempts(r.attempts ?? [])
        }
      } else {
        const msg = `${r.error ?? 'AI 解读不可用，当前展示规则解读'}${chain ? `（${chain}）` : ''}`
        if (isModule) setModuleNote(p => ({ ...p, [n!]: msg }))
        else { setAiNote(msg); setAttempts(r.attempts ?? []) }
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : 'AI 解读失败，当前展示规则解读'
      if (alive.current) {
        if (isModule) setModuleNote(p => ({ ...p, [n!]: msg }))
        else setAiNote(msg)
      }
    } finally {
      if (alive.current) {
        if (isModule) setModuleBusy(p => ({ ...p, [n!]: false }))
        else setAiBusy(false)
      }
    }
  }, [])

  const seriesOf = (ids: string[]): ChartSeries[] => ids
    .filter(id => snap?.series[id])
    .map(id => ({ id, label: snap!.series[id].label.replace(/\s*\(.*\)/, ''),
      points: snap!.series[id].points, freq: snap!.series[id].freq, unit: snap!.series[id].unit }))

  return (
    <div style={{ minHeight: '100%', background: 'hsl(var(--base))', padding: '16px 20px 48px', color: PRIMARY, fontFamily: 'inherit' }}>
      <div style={{ maxWidth: 1280, margin: '0 auto' }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'flex-end', justifyContent: 'space-between', gap: 12, marginBottom: 16 }}>
          <div>
            <h1 style={{ fontSize: 22, fontWeight: 500, margin: 0 }}>全球宏观驾驶舱</h1>
            <p style={{ ...small, margin: '4px 0 0' }}>
              数据截至 {snap?.as_of ?? '—'} · {snap?.status.series_count ?? 0} 条序列 / 5 个模块 · 各指标保留自身发布日期 · 快照落盘 {snap?.generated_at?.replace('T', ' ').slice(0, 19) ?? '—'}
              {refreshing && <span style={{ color: 'hsl(var(--warning))', marginLeft: 8 }}>· 后台刷新中，当前展示已落盘快照</span>}
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <span style={{ ...small, color: SECOND }}>AI 模型链：{aiCfg?.chain?.join(' → ') || '读取中…'}</span>
            <button onClick={() => void runAi(false)} disabled={aiBusy || !snap} style={btn}>{aiBusy ? '生成中…' : ai ? '刷新 AI 解读' : '生成 AI 解读'}</button>
            <button onClick={() => void runAi(true)} disabled={aiBusy || !snap} style={{ ...btn, borderColor: BORDER, background: 'transparent', color: SECOND }}>重新生成</button>
            <button onClick={() => void load(true)} disabled={busy} style={{ ...btn, background: ACCENT, borderColor: ACCENT, color: '#fff' }}>{busy ? '刷新中…' : '刷新数据'}</button>
          </div>
        </div>
        {err && <div style={{ ...card, borderColor: BULL, color: BULL, marginBottom: 14, fontSize: 12 }}>读取失败：{err}</div>}
        {!snap && !err && <div style={{ ...card, fontSize: 13, color: SECOND }}>正在读取宏观数据…</div>}
        {snap && <>
          {snap.status.errors.length > 0 && <div style={{ ...small, ...card, marginBottom: 14, color: 'hsl(var(--warning))' }}>
            部分数据源未取到，已回退到上次缓存并标记 stale：{snap.status.errors.join('；')}
          </div>}
          <TopCards snap={snap} />
          <Explanation snap={snap} ai={ai} aiNote={aiNote} attempts={attempts} />
          <AiConfigPanel cfg={aiCfg} onSaved={setAiCfg} />
          <Module01 snap={snap} seriesOf={seriesOf} facts={snap.module_facts?.['01']} payload={moduleAi['01']}
            busy={!!moduleBusy['01']} note={moduleNote['01']} onRun={force => void runAi(force, 'module', '01')} />
          {snap.modules.map(m => <ModuleSection key={m.n} m={m} snap={snap} seriesOf={seriesOf}
            facts={snap.module_facts?.[m.n]} payload={moduleAi[m.n]} busy={!!moduleBusy[m.n]}
            note={moduleNote[m.n]} onRun={force => void runAi(force, 'module', m.n)} />)}
          <div style={{ ...small, ...card, marginTop: 18 }}>
            <b style={{ fontWeight: 500, color: SECOND }}>口径与来源</b><br />
            {snap.status.note} {snap.rules.window_note}<br />
            FRED（免密钥公开 CSV）、美国财政部 TIPS 实际收益率曲线、WeStock CLI（外汇/商品日K、中美结构化宏观，带 INFO_DATE 公告日）、gold-api（现货金）、宿主本地日K与同花顺行业分类（A股内部结构，只读）。
            CME FedWatch 概率、通胀掉期、ISM PMI、两融余额、沪深300 本地指数池不可得，均在对应模块标注缺失，未以推测值代替。<br />
            {snap.rules.coverage ?? ''}<br />{snap.rules.a_share.caveat}
          </div>
        </>}
      </div>
    </div>
  )
}

const btn: React.CSSProperties = { height: 32, padding: '0 12px', borderRadius: 8, border: `1px solid ${BORDER}`,
  background: SURFACE, color: PRIMARY, fontSize: 12, cursor: 'pointer' }
const input: React.CSSProperties = { height: 28, padding: '0 8px', borderRadius: 6, border: `1px solid ${BORDER}`,
  background: 'hsl(var(--base))', color: PRIMARY, fontSize: 12, minWidth: 180 }

const CARD_UNIT: Record<string, string> = { DXY: '指数点', REAL10: '%', GOLD: '美元/盎司' }

function TopCards({ snap }: { snap: Snap }) {
  return <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 12, marginBottom: 16 }}>
    {snap.cards.map(c => {
      const kind = c.id === 'REAL10' ? 'diff_bp' : 'pct_change'
      return <div key={c.id} style={card}>
        <div style={{ fontSize: 12, color: SECOND }}>{c.label}</div>
        <div style={{ fontSize: 26, fontWeight: 500, marginTop: 4, fontVariantNumeric: 'tabular-nums' }}>
          {c.value == null ? '—' : c.value.toFixed(2)}
          {c.id === 'REAL10' ? '%' : ''}
        </div>
        <div style={{ fontSize: 12, color: color(c.delta), marginTop: 2 }}>
          {c.delta_label} {fmtDelta(c.delta, kind)}
          <span style={{ color: MUTED, marginLeft: 8 }}>{c.date ?? ''}</span>
        </div>
        <AxisSparkline points={c.points.slice(-40)} unit={CARD_UNIT[c.id] ?? ''} window={c.delta_label} />
        <div style={small}>{c.note ?? `${c.source} · ${c.stale ? '数据缺失/已标记 stale' : '已核验发布日期'}`}</div>
      </div>
    })}
  </div>
}

function Section({ n, title, note, children }: { n: string; title: string; note?: string; children: React.ReactNode }) {
  return <section style={{ ...card, marginBottom: 14 }}>
    <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, marginBottom: 12, flexWrap: 'wrap' }}>
      <span style={{ fontSize: 12, color: ACCENT, fontVariantNumeric: 'tabular-nums' }}>{n}</span>
      <h2 style={h2}>{title}</h2>
      {note && <span style={small}>{note}</span>}
    </div>
    {children}
  </section>
}

function Explanation({ snap, ai, aiNote, attempts }: { snap: Snap; ai: AiPayload | null; aiNote: string; attempts: Attempt[] }) {
  const r = snap.rules
  const changes = r.changes.map(c => ({ ...c, text: ai?.changes.find(x => x.id === c.id)?.text ?? '' }))
  const notes = r.notes ?? []
  return <Section n="00" title="宏观速览 · 回答三个问题" note="规则层生成，AI 仅补充措辞">
    <div style={{ fontSize: 14, lineHeight: 1.8, marginBottom: 14, color: PRIMARY }}>
      {ai?.headline || r.headline}
    </div>
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(290px, 1fr))', gap: 12 }}>
      <div>
        <div style={{ ...h2, fontSize: 13, marginBottom: 8 }}>1 · 当前发生了什么变化</div>
        {changes.length === 0 && <div style={small}>数据不足</div>}
        {changes.map(c => <div key={c.id} style={{ display: 'flex', gap: 8, fontSize: 12, lineHeight: 1.7, padding: '5px 0', borderBottom: `1px solid ${BORDER}` }}>
          <span style={{ color: color(c.delta), minWidth: 62, fontWeight: 500 }}>{c.delta_text}</span>
          <span><b style={{ fontWeight: 500 }}>{c.label}</b> {c.direction}
            <span style={{ color: MUTED }}> · {c.window} · {c.as_of}</span>
            {c.text && <div style={{ color: SECOND, marginTop: 2 }}>{c.text}</div>}
          </span>
        </div>)}
      </div>
      <div>
        <div style={{ ...h2, fontSize: 13, marginBottom: 8 }}>2 · 背后的驱动因素</div>
        {r.drivers.map(d => <div key={d.tag} style={{ fontSize: 12, lineHeight: 1.8, padding: '4px 0', borderBottom: `1px solid ${BORDER}` }}>
          <b style={{ fontWeight: 500 }}>{d.label}</b> <span style={{ color: SECOND }}>{d.summary}</span>
          {d.evidence.length > 0 && <span style={{ color: MUTED }}> · {d.evidence.join(' / ')}</span>}
          {ai?.drivers.find(x => x.tag === d.tag)?.text && <div style={{ color: SECOND }}>{ai.drivers.find(x => x.tag === d.tag)!.text}</div>}
        </div>)}
      </div>
      <div>
        <div style={{ ...h2, fontSize: 13, marginBottom: 8 }}>3 · 对A股意味着什么</div>
        <div style={{ ...small, color: BULL }}>可能受益：{(ai?.a_share.beneficiaries.length ? ai.a_share.beneficiaries : r.a_share.beneficiaries).join('、')}</div>
        <div style={{ ...small, color: BEAR, marginTop: 4 }}>可能承压：{(ai?.a_share.pressured.length ? ai.a_share.pressured : r.a_share.pressured).join('、')}</div>
        <div style={{ ...small, marginTop: 8, color: SECOND }}>
          <b style={{ fontWeight: 500 }}>市场正在交易什么预期</b>
          <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>
            {(ai?.a_share.pricing.length ? ai.a_share.pricing : r.a_share.pricing).map((p, i) => <li key={i}>{p}</li>)}
          </ul>
        </div>
      </div>
    </div>
    {notes.length > 0 && <div style={{ marginTop: 14, borderTop: `1px solid ${BORDER}`, paddingTop: 10 }}>
      <div style={{ ...h2, fontSize: 13, marginBottom: 6 }}>结构性观察 · 隐含假设与归因边界</div>
      {notes.map(n => <div key={n.id} style={{ fontSize: 12, lineHeight: 1.75, padding: '6px 0', borderBottom: `1px solid ${BORDER}` }}>
        <b style={{ fontWeight: 500 }}>{n.label}</b>
        <div style={{ color: SECOND }}>{n.text}</div>
        <div style={{ color: 'hsl(var(--warning))' }}>隐含假设 / 边界：{n.assumption}</div>
        {ai?.notes.find(x => x.id === n.id)?.text && <div style={{ color: ACCENT, marginTop: 2 }}>AI：{ai.notes.find(x => x.id === n.id)!.text}</div>}
      </div>)}
    </div>}
    <div style={{ ...small, marginTop: 12, borderTop: `1px solid ${BORDER}`, paddingTop: 8 }}>
      {ai ? <span>「AI 解读」已启用：以上补充措辞由项目内 AI 生成，数值与证据均来自规则 facts。{ai.risk}</span>
        : <span>当前为纯规则解读；点击右上角「生成 AI 解读」可补充措辞。{aiNote}</span>}
      {attempts.length > 0 && <div style={{ marginTop: 4 }}>模型链：{attempts.map(a => `${a.model}${a.ok ? ' ✓' : ` ✗ ${a.error ?? ''}`}`).join(' → ')}</div>}
    </div>
  </Section>
}

/** AI 解读配置栏目：主模型/备用模型链/超时与「配置方法」全部可见可改。 */
function AiConfigPanel({ cfg, onSaved }: { cfg: AiConfig | null; onSaved: (c: AiConfig) => void }) {
  const [open, setOpen] = useState(false)
  const [fallbacks, setFallbacks] = useState('')
  const [primary, setPrimary] = useState('')
  const [timeout, setTimeout] = useState('')
  const [effort, setEffort] = useState('none')
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState('')
  useEffect(() => {
    if (!cfg) return
    setFallbacks((cfg.fallback_models ?? []).join(', '))
    setPrimary(cfg.primary_model ?? '')
    setTimeout(String(cfg.timeout_s ?? ''))
    setEffort(cfg.reasoning_effort ?? 'none')
  }, [cfg])
  const save = async () => {
    setSaving(true); setMsg('')
    try {
      const body: Record<string, unknown> = { fallback_models: fallbacks, timeout_s: Number(timeout), reasoning_effort: effort }
      if (primary && primary !== cfg?.primary_model) body.primary_model = primary
      const c = await ctx.api.extensionRequest<AiConfig>(EXT, 'ai-config',
        { method: 'POST', body: JSON.stringify(body), quiet: true })
      onSaved(c); setMsg('配置已保存并立即生效'); void ctx.api.extensionRequest(EXT, 'status', { quiet: true })
    } catch (e) { setMsg(e instanceof Error ? e.message : '保存失败') }
    finally { setSaving(false) }
  }
  return <Section n="AI" title="AI 解读配置" note="主模型 / 备用模型降级链 / 单模型超时">
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center', fontSize: 12 }}>
      <span style={{ color: SECOND }}>接入方式：{cfg?.provider ?? '—'} · {cfg?.protocol ?? '—'}</span>
      <span style={{ color: cfg?.configured ? BULL : BEAR }}>{cfg?.configured ? '已配置' : '未配置'}</span>
      <span style={{ color: SECOND }}>主模型：{cfg?.primary_model || '—'}</span>
      <span style={{ color: SECOND }}>降级链：<b style={{ fontWeight: 500, color: PRIMARY }}>{cfg?.chain?.join(' → ') || '—'}</b></span>
      <span style={{ color: SECOND }}>单模型超时：{cfg?.timeout_s ?? '—'}s</span>
      <span style={{ color: SECOND }}>推理档：{cfg?.reasoning_effort ?? 'none'}</span>
      <button onClick={() => setOpen(v => !v)} style={{ ...btn, height: 26 }}>{open ? '收起配置' : '展开配置 / 查看配置方法'}</button>
    </div>
    {(cfg?.howto?.length ?? 0) > 0 && <div style={{ ...small, marginTop: 8 }}>
      <b style={{ fontWeight: 500, color: SECOND }}>配置方法</b>
      <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>
        {cfg!.howto.map((x, i) => <li key={i}>{x}</li>)}
      </ul>
      <div>配置文件：{cfg!.config_path || 'data/macro/ai_config.json'} · 主模型与 Key：{cfg!.secrets_path || 'data/user_data/secrets.json'}</div>
      {!cfg!.supports_model_override && <div style={{ color: BEAR }}>当前宿主不支持单请求模型覆盖，降级链不可用；请更新主仓后端。</div>}
    </div>}
    {open && <div style={{ marginTop: 10, borderTop: `1px solid ${BORDER}`, paddingTop: 10, display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center' }}>
      <label style={{ fontSize: 11, color: SECOND }}>备用模型（逗号分隔，按优先级）
        <input style={{ ...input, marginLeft: 6 }} value={fallbacks} onChange={e => setFallbacks(e.target.value)} placeholder="hy4-flash" />
      </label>
      <label style={{ fontSize: 11, color: SECOND }}>单模型超时（秒）
        <input style={{ ...input, minWidth: 70, marginLeft: 6 }} value={timeout} onChange={e => setTimeout(e.target.value)} />
      </label>
      <label style={{ fontSize: 11, color: SECOND }}>推理档（推理模型建议 none）
        <select style={{ ...input, minWidth: 90, marginLeft: 6 }} value={effort} onChange={e => setEffort(e.target.value)}>
          {['none', 'minimal', 'low', 'medium', 'high'].map(x => <option key={x} value={x}>{x}</option>)}
        </select>
      </label>
      <label style={{ fontSize: 11, color: SECOND }}>全局主模型（谨慎修改）
        <input style={{ ...input, minWidth: 120, marginLeft: 6 }} value={primary} onChange={e => setPrimary(e.target.value)} />
      </label>
      <button onClick={() => void save()} disabled={saving} style={{ ...btn, height: 28 }}>{saving ? '保存中…' : '保存配置'}</button>
      {msg && <span style={{ fontSize: 11, color: SECOND }}>{msg}</span>}
    </div>}
  </Section>
}

/** 模块级 AI 解读：规则 facts 打底，AI 只补充措辞；超时会显示模型链。 */
function ModuleAi({ facts, payload, busy, note, onRun }: {
  facts?: ModuleFacts; payload?: ModuleAiPayload; busy: boolean; note?: string; onRun: (force: boolean) => void
}) {
  if (!facts) return null
  const aiInsights = new Map((payload?.insights ?? []).map(i => [i.id, i.text]))
  return <div style={{ marginTop: 12, borderTop: `1px solid ${BORDER}`, paddingTop: 10 }}>
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', marginBottom: 6 }}>
      <span style={{ ...h2, fontSize: 13 }}>AI 解读 · 本模块</span>
      <button onClick={() => onRun(false)} disabled={busy} style={{ ...btn, height: 26 }}>
        {busy ? '生成中…' : payload ? '刷新本模块解读' : '生成本模块 AI 解读'}</button>
      <button onClick={() => onRun(true)} disabled={busy} style={{ ...btn, height: 26, color: SECOND }}>重新生成</button>
      <span style={small}>规则 facts 打底，AI 只在白名单内补充措辞</span>
    </div>
    <div style={{ fontSize: 12, lineHeight: 1.8, marginBottom: 6 }}>{payload?.headline || facts.headline}</div>
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 10 }}>
      {(facts.insights ?? []).map(i => <div key={i.id} style={{ border: `1px solid ${BORDER}`, borderRadius: 8, padding: 8, fontSize: 11, lineHeight: 1.7 }}>
        <b style={{ fontWeight: 500, color: PRIMARY }}>{i.label}</b>
        <div style={{ color: SECOND }}>{i.text}</div>
        {i.assumption && <div style={{ color: 'hsl(var(--warning))', marginTop: 3 }}>隐含假设 / 边界：{i.assumption}</div>}
        {aiInsights.get(i.id) && <div style={{ color: ACCENT, marginTop: 3 }}>AI：{aiInsights.get(i.id)}</div>}
        {i.evidence?.length > 0 && <div style={{ color: MUTED, marginTop: 3 }}>证据：{i.evidence.join(' / ')}</div>}
      </div>)}
    </div>
    <div style={{ ...small, marginTop: 8 }}>{payload?.caveat || facts.caveat} · {facts.coverage}</div>
    {note && <div style={{ ...small, color: SECOND, marginTop: 4 }}>{note}</div>}
  </div>
}

function useRangeBar(seriesOf: (ids: string[]) => ChartSeries[], specs: ChartSpec[]) {
  const { range, setRange } = useTimeRange()
  const all = seriesOf(specs.flatMap(c => c.ids))
  const [lo, hi] = seriesDomain(all)
  const spanDays = Math.max(30, Math.ceil((hi - lo) / 86400000))
  const effective = { ...range, anchor: hi || undefined, spanDays }
  return { range: effective, bar: <TimeRangeBar range={effective} onChange={setRange} spanDays={spanDays} /> }
}

function Module01({ snap, seriesOf, facts, payload, busy, note, onRun }: {
  snap: Snap; seriesOf: (ids: string[]) => ChartSeries[]; facts?: ModuleFacts
  payload?: ModuleAiPayload; busy: boolean; note?: string; onRun: (force: boolean) => void
}) {
  const groups = [
    { key: 'nominal', title: '2Y / 10Y / 30Y 美债名义收益率', ids: ['DGS2', 'DGS10', 'DGS30'] },
    { key: 'real', title: '5Y / 7Y / 10Y / 20Y / 30Y 实际收益率 (TIPS)', ids: ['REAL5YEAR', 'REAL7YEAR', 'REAL10YEAR', 'REAL20YEAR', 'REAL30YEAR'] },
    { key: 'breakeven', title: '盈亏平衡通胀率与远期通胀预期', ids: ['T5YIE', 'T10YIE', 'T5YIFR'] },
    { key: 'policy', title: '联邦基金利率预期', ids: ['DFEDTARU', 'DFEDTARL', 'EFFR', 'ZQ_IMPLIED', 'DGS2'] },
  ]
  const { range, bar } = useRangeBar(seriesOf, groups)
  return <Section n="01" title="美国货币政策与利率" note="核心监测：政策利率预期 · 名义收益率 · 实际收益率 · 通胀预期">
    {bar}
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(420px, 1fr))', gap: 14 }}>
      {groups.map(g => <div key={g.key} style={{ border: `1px solid ${BORDER}`, borderRadius: 10, padding: 12 }}>
        <div style={{ fontSize: 13, fontWeight: 500, marginBottom: 2 }}>{g.title}</div>
        <div style={{ ...small, marginBottom: 8 }}>{snap.groups[g.key]?.note}</div>
        <LineChart series={seriesOf(g.ids)} range={range} />
      </div>)}
    </div>
    <div style={{ ...small, marginTop: 12 }}>
      政策利率预期不使用 CME FedWatch：目标区间来自 FRED（DFEDTARU/DFEDTARL），有效利率 EFFR，隐含路径用 30 天联邦基金期货 `fuZQ` 价格换算 `100 − 价格`，再与 2Y 收益率对照观察「预期相对上周/上月的变化」。纵轴单位 %，横轴为各自发布日期；收益率变化用 bp。
    </div>
    <ModuleAi facts={facts} payload={payload} busy={busy} note={note} onRun={onRun} />
  </Section>
}

const UNIT_SUFFIX: Record<string, string> = { pct: '%', index: '', price: '', fx: '', mn_usd: ' 百万$', trn_usd: ' 万亿$', k: ' 千' }
function fmtValue(v: number | null | undefined, unit: string) {
  if (v == null) return '—'
  const abs = Math.abs(v)
  return `${v.toFixed(abs >= 1000 ? 0 : abs >= 100 ? 1 : 2)}${UNIT_SUFFIX[unit] ?? ''}`
}
function fmtSeriesDelta(s: Series) {
  const d = fmtDelta(s.delta, s.change_kind)
  return s.change_kind === 'diff' && s.unit === 'pct' && s.delta != null ? `${d}pp` : d
}
const th: React.CSSProperties = { textAlign: 'left', fontWeight: 500, color: SECOND, padding: '5px 8px', borderBottom: `1px solid ${BORDER}`, whiteSpace: 'nowrap' }
const td: React.CSSProperties = { padding: '5px 8px', borderBottom: `1px solid ${BORDER}`, whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }

/** 低/混合频率序列的读数表：发布日期、公告日、窗口变化、来源、stale 全部可见。 */
function SeriesTable({ ids, snap }: { ids: string[]; snap: Snap }) {
  return <div style={{ overflowX: 'auto', border: `1px solid ${BORDER}`, borderRadius: 10 }}>
    <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11 }}>
      <thead><tr>
        <th style={th}>指标</th><th style={th}>最新值</th><th style={th}>统计日</th>
        <th style={th}>公告日</th><th style={th}>窗口变化</th><th style={th}>频率</th><th style={th}>来源</th>
      </tr></thead>
      <tbody>{ids.map(id => {
        const s = snap.series[id]
        if (!s) return null
        return <tr key={id}>
          <td style={{ ...td, color: PRIMARY, minWidth: 150 }}>{s.label}{s.stale && <span style={{ color: 'hsl(var(--warning))', marginLeft: 5 }}>stale</span>}</td>
          <td style={td}>{fmtValue(s.last, s.unit)}</td>
          <td style={{ ...td, color: MUTED }}>{s.last_date ?? '—'}</td>
          <td style={{ ...td, color: MUTED }}>{s.announce_date ?? '—'}</td>
          <td style={{ ...td, color: color(s.delta) }}>{fmtSeriesDelta(s)}<span style={{ color: MUTED, marginLeft: 4 }}>{s.delta_label}</span></td>
          <td style={{ ...td, color: MUTED }}>{s.freq}</td>
          <td style={{ ...td, color: MUTED }}>{s.source}</td>
        </tr>
      })}</tbody>
    </table>
  </div>
}

/** 模块 02-05 通用渲染：图表 / 读数表 / 口径说明由后端 modules 清单驱动。 */
function ModuleSection({ m, snap, seriesOf, facts, payload, busy, note, onRun }: {
  m: ModuleSpec; snap: Snap; seriesOf: (ids: string[]) => ChartSeries[]; facts?: ModuleFacts
  payload?: ModuleAiPayload; busy: boolean; note?: string; onRun: (force: boolean) => void
}) {
  const { range, bar } = useRangeBar(seriesOf, m.charts)
  return <Section n={m.n} title={m.title} note={m.note}>
    {bar}
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(420px, 1fr))', gap: 14, marginBottom: 14 }}>
      {m.charts.map(c => <div key={c.title} style={{ border: `1px solid ${BORDER}`, borderRadius: 10, padding: 12 }}>
        <div style={{ fontSize: 13, fontWeight: 500, marginBottom: 2 }}>{c.title}</div>
        <div style={{ ...small, marginBottom: 8 }}>{c.note ?? ''}</div>
        <LineChart series={seriesOf(c.ids)} rebased={!!c.rebased} range={range} />
      </div>)}
    </div>
    {m.tables.map(t => <div key={t.title} style={{ marginBottom: 12 }}>
      <div style={{ ...h2, fontSize: 13, marginBottom: 8 }}>{t.title}</div>
      <SeriesTable ids={t.ids} snap={snap} />
    </div>)}
    <div style={small}>{m.footnote}</div>
    {m.n === '05' && <AShareStructure local={snap.local} />}
    <ModuleAi facts={facts} payload={payload} busy={busy} note={note} onRun={onRun} />
  </Section>
}

/** A股内部结构：本地日K与行业分类直接计算，缺失项明确列出。 */
function AShareStructure({ local }: { local: LocalData }) {
  const amt = local.amount?.points ?? []
  return <div style={{ marginTop: 14, borderTop: `1px solid ${BORDER}`, paddingTop: 12 }}>
    <div style={{ ...h2, fontSize: 13, marginBottom: 4 }}>A股内部结构</div>
    <div style={{ ...small, marginBottom: 10 }}>本地日K只读计算 · 数据截至 {local.as_of ?? '—'} · 当日未完成 bar 已剔除</div>
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 12 }}>
      <div style={{ border: `1px solid ${BORDER}`, borderRadius: 10, padding: 12 }}>
        <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 8 }}>主要指数 · 近20交易日</div>
        {(local.indices ?? []).length === 0 && <div style={small}>本地指数数据不足</div>}
        {(local.indices ?? []).map(x => <div key={x.id} style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, padding: '4px 0', borderBottom: `1px solid ${BORDER}` }}>
          <span>{x.label} <span style={{ color: MUTED }}>{x.id}</span></span>
          <span>{x.last.toFixed(2)} <span style={{ color: color(x.delta) }}>{fmtDelta(x.delta, 'pct_change')}</span></span>
        </div>)}
      </div>
      <div style={{ border: `1px solid ${BORDER}`, borderRadius: 10, padding: 12 }}>
        <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>全A成交额（亿元）</div>
        <div style={{ ...small, marginBottom: 6 }}>个股 amount 求和 / 1e8；最新 {fmtValue(amt.at(-1)?.[1], '')}</div>
        <LineChart series={[{ id: 'amount', label: '全A成交额', points: amt.slice(-60), unit: '', freq: 'daily' }]} height={150} unit="" />
      </div>
      <div style={{ border: `1px solid ${BORDER}`, borderRadius: 10, padding: 12 }}>
        <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>行业相对强弱 · 20 交易日</div>
        <div style={{ ...small, marginBottom: 8 }}>
          同花顺一级行业等权收益，成分 ≥5 只，共 {local.sectors?.count ?? 0} 个行业 · {local.sectors?.window ?? ''}
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
          <div><div style={{ ...small, color: BULL }}>领先</div>
            {(local.sectors?.leaders ?? []).map(x => <div key={x.name} style={{ fontSize: 11, lineHeight: 1.8, display: 'flex', justifyContent: 'space-between' }}>
              <span>{x.name}</span><span style={{ color: BULL }}>{x.ret.toFixed(2)}%</span></div>)}</div>
          <div><div style={{ ...small, color: BEAR }}>落后</div>
            {(local.sectors?.laggards ?? []).map(x => <div key={x.name} style={{ fontSize: 11, lineHeight: 1.8, display: 'flex', justifyContent: 'space-between' }}>
              <span>{x.name}</span><span style={{ color: BEAR }}>{x.ret.toFixed(2)}%</span></div>)}</div>
        </div>
      </div>
    </div>
    <div style={{ ...small, marginTop: 10 }}>未接入：{(local.missing ?? []).join('；')}</div>
  </div>
}
