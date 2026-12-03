/** ML 合成研究 — 用因子库成员拟合未来收益, 产出可注册的单因子。 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BrainCircuit, Play, Trash2, TriangleAlert } from 'lucide-react'
import { toast } from '@/components/Toast'
import { api, type SynthesisRunSummary } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { FactorSourceToolbar } from './FactorSourceToolbar'
import {
  DEFAULT_FILTER,
  type FactorFilterState,
  STATUS_LABEL,
  buildCandidateMeta,
  candidateIdsByIc,
  filterFactorOptions,
  formatIc,
  isComposable,
} from './factorSourceFilter'

const INPUT_CLS = 'h-8 w-full min-w-0 rounded-input border border-border bg-surface px-2.5 py-1.5 text-xs text-foreground focus:border-accent focus:outline-none'
const LABEL_CLS = 'text-[10px] text-muted'
const MAX_MEMBERS = 8
const MIN_MEMBERS = 2
/** 后端 COMPOSITE_ID_PATTERN: 合成因子 id 必须以 cf_ 开头。 */
const FACTOR_ID_RE = /^cf_[a-z0-9_]{1,40}$/
const NUMERIC_PARAMS = [
  'holding_days', 'train_window', 'oos_window', 'embargo', 'lookback_days',
  'ridge_alpha', 'lgbm_trees', 'lgbm_leaves', 'lgbm_lr',
] as const

type ModelType = 'ridge' | 'boosting'

const DEFAULTS = {
  model: 'ridge' as ModelType,
  holding_days: 5,
  train_window: 120,
  oos_window: 40,
  embargo: 1,
  lookback_days: 900,
  ridge_alpha: 10,
  lgbm_trees: 200,
  lgbm_leaves: 15,
  lgbm_lr: 0.05,
  expanding: true,
}

const NO_MEMBERS: string[] = []

function fmt(value: number | null | undefined, digits = 4): string {
  return value == null || !Number.isFinite(value) ? '—' : value.toFixed(digits)
}

function initialMemberList(ids: string[]): string[] {
  return [...new Set(ids.filter(Boolean))].slice(0, MAX_MEMBERS)
}

function NumberField({ label, value, onChange, title }: {
  label: string
  value: number
  onChange: (v: number) => void
  title?: string
}) {
  return (
    <label className="block min-w-0" title={title}>
      <span className={LABEL_CLS}>{label}</span>
      <input
        type="number"
        value={value}
        onChange={event => onChange(Number(event.target.value))}
        className={`${INPUT_CLS} mt-1 font-mono`}
        aria-label={label}
      />
    </label>
  )
}

export function FactorSynthesis({
  onInspect,
  initialMembers = NO_MEMBERS,
}: {
  onInspect?: (factorId: string) => void
  /** 候选方案对话框「送合成研究」跳转时预填的成员 id */
  initialMembers?: string[]
}) {
  const queryClient = useQueryClient()
  const [filter, setFilter] = useState<FactorFilterState>({
    ...DEFAULT_FILTER,
    source: initialMembers.length > 0 ? 'candidates' : 'all',
  })
  const [members, setMembers] = useState<string[]>(() => initialMemberList(initialMembers))
  const [label, setLabel] = useState(initialMembers.length > 0 ? '候选方案合成' : '')
  const [factorId, setFactorId] = useState('')
  const [params, setParams] = useState(DEFAULTS)
  const [jobId, setJobId] = useState('')
  const [selectedRun, setSelectedRun] = useState<string | null>(null)
  const [blockedDelete, setBlockedDelete] = useState<{ id: string; references: string[] } | null>(null)
  const presetApplied = useRef(false)

  const lib = useQuery({
    queryKey: QK.factorLibrary('all'),
    queryFn: () => api.factorLibrary(),
    staleTime: 60_000,
  })
  // 与「候选方案」对话框 / 因子组合页共用同一 QueryKey 缓存。
  const researchCandidates = useQuery({ queryKey: QK.researchCandidates, queryFn: api.researchCandidates })
  const runs = useQuery({
    queryKey: ['factor-synthesis-runs'],
    queryFn: () => api.factorSynthesisRuns(),
  })
  const job = useQuery({
    queryKey: ['factor-synthesis-job', jobId],
    queryFn: () => api.factorSynthesisJob(jobId),
    enabled: Boolean(jobId),
    refetchInterval: current => {
      const status = current.state.data?.status
      return status === 'done' || status === 'error' || status === 'not_found' ? false : 900
    },
  })
  const detail = useQuery({
    queryKey: ['factor-synthesis-detail', selectedRun],
    queryFn: () => api.factorSynthesisRunDetail(selectedRun ?? ''),
    enabled: Boolean(selectedRun),
  })

  const running = ['queued', 'loading', 'training'].includes(job.data?.status ?? '')

  useEffect(() => {
    if (job.data?.status !== 'done') return
    const finishedId = job.data.result?.id
    if (finishedId) setSelectedRun(finishedId)
    void queryClient.invalidateQueries({ queryKey: ['factor-synthesis-runs'] })
    void queryClient.invalidateQueries({ queryKey: ['factors-library'] })
    toast(`已注册合成因子 ${finishedId ?? ''}`, 'success')
  }, [job.data?.status, job.data?.result?.id, queryClient])

  const start = useMutation({
    mutationFn: () => api.factorSynthesisRun({
      id: factorId.trim() || undefined,
      label: label.trim(),
      members,
      ...params,
    }),
    onSuccess: payload => {
      setSelectedRun(null)
      setJobId(payload.job_id)
    },
    onError: (error: Error) => toast(`启动失败 · ${error.message}`, 'error'),
  })
  const remove = useMutation({
    mutationFn: ({ id, force }: { id: string; force: boolean }) =>
      api.factorSynthesisDelete(id, force),
    onSuccess: data => {
      setSelectedRun(null)
      setBlockedDelete(null)
      void queryClient.invalidateQueries({ queryKey: ['factor-synthesis-runs'] })
      void queryClient.invalidateQueries({ queryKey: ['factors-library'] })
      const refs = data.removed_references ?? []
      toast(refs.length > 0
        ? `已强制删除 · ${refs.length} 处引用需手动调整 (${refs.join('、')})`
        : '已删除合成记录与因子', 'success')
    },
    onError: (error: Error, variables) => {
      // 409 时 detail 是 {message, references}, request() 已 stringify 成 JSON 文本。
      try {
        const parsed = JSON.parse(error.message) as { references?: string[] }
        if (Array.isArray(parsed.references) && parsed.references.length > 0) {
          setBlockedDelete({ id: variables.id, references: parsed.references })
          return
        }
      } catch { /* 非 JSON 报错走通用提示 */ }
      toast(`删除失败 · ${error.message}`, 'error')
    },
  })

  const factors = lib.data?.factors ?? []
  const candidateMeta = useMemo(
    () => buildCandidateMeta(researchCandidates.data?.items ?? []),
    [researchCandidates.data],
  )
  const composableIds = useMemo(
    () => new Set(factors.filter(isComposable).map(item => item.id)),
    [factors],
  )
  const candidateCount = useMemo(
    () => [...candidateMeta.values()].filter(meta => composableIds.has(meta.id)).length,
    [candidateMeta, composableIds],
  )
  const options = useMemo(
    () => filterFactorOptions(factors, filter, candidateMeta),
    [factors, filter, candidateMeta],
  )

  // 候选方案里可能残留已归档/已删除的因子 id: 库加载完成后只保留注册表里的。
  useEffect(() => {
    if (presetApplied.current || initialMembers.length === 0 || lib.isLoading) return
    presetApplied.current = true
    setMembers(initialMemberList(initialMembers.filter(id => composableIds.has(id))))
  }, [initialMembers, lib.isLoading, composableIds])

  const patchFilter = (patch: Partial<FactorFilterState>) =>
    setFilter(current => ({ ...current, ...patch }))
  const addCandidates = () => {
    const remaining = MAX_MEMBERS - members.length
    if (remaining <= 0) return
    const fresh = options.filter(option => !members.includes(option.factor.id))
    const ids = candidateIdsByIc(fresh, remaining)
    if (ids.length > 0) setMembers(current => [...current, ...ids])
  }

  const toggle = (id: string) => setMembers(current =>
    current.includes(id) ? current.filter(item => item !== id)
      : current.length < MAX_MEMBERS ? [...current, id] : current,
  )
  const setParam = <K extends keyof typeof DEFAULTS>(key: K, value: typeof DEFAULTS[K]) =>
    setParams(current => ({ ...current, [key]: value }))

  const history = runs.data?.runs ?? []
  // 选中历史记录时展示该次运行的指标; 否则展示刚跑完的 job 结果。
  const selectedSummary = selectedRun ? history.find(run => run.id === selectedRun) ?? null : null
  const result = selectedSummary ?? job.data?.result ?? null
  const metrics = result?.metrics ?? null
  const idInvalid = factorId.trim().length > 0 && !FACTOR_ID_RE.test(factorId.trim())
  const paramsInvalid = NUMERIC_PARAMS.some(key => !Number.isFinite(params[key]) || params[key] <= 0)
  const modelsMissing = (result?.models_total ?? 0) > 0
    && (result?.models_available ?? 0) < (result?.models_total ?? 0)
  const canRun = label.trim().length > 0 && members.length >= MIN_MEMBERS
    && !running && !start.isPending && !idInvalid && !paramsInvalid

  return (
    <div className="grid h-full min-h-0 grid-cols-1 gap-3 overflow-hidden xl:grid-cols-[21rem_minmax(0,1fr)]">
      <section className="flex min-h-0 flex-col gap-2 overflow-y-auto rounded-card border border-border bg-surface/80 p-3">
        <div className="flex items-center gap-2">
          <BrainCircuit className="h-4 w-4 shrink-0 text-accent" />
          <span className="text-sm font-medium text-foreground">合成配置</span>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <label className="block min-w-0">
            <span className={LABEL_CLS}>组合名称（必填）</span>
            <input type="text" value={label} onChange={e => setLabel(e.target.value)} placeholder="例如 量价低波合成" className={`${INPUT_CLS} mt-1`} />
          </label>
          <label className="block min-w-0">
            <span className={LABEL_CLS}>因子 id（留空自动生成）</span>
            <input type="text" value={factorId} onChange={e => setFactorId(e.target.value)} placeholder="cf_ml_xxxxxx" className={`${INPUT_CLS} mt-1 font-mono`} />
          </label>
        </div>
        {(idInvalid || paramsInvalid) && (
          <div className="text-[10px] text-danger">
            {idInvalid ? '因子 id 需匹配 cf_[a-z0-9_]{1,40}' : '所有数值参数必须是正数'}
          </div>
        )}

        <div className="flex items-center gap-1.5">
          <span className={LABEL_CLS}>模型</span>
          {(['ridge', 'boosting'] as ModelType[]).map(value => (
            <button
              key={value}
              type="button"
              onClick={() => setParam('model', value)}
              className={`rounded-btn border px-2 py-0.5 text-[11px] font-medium transition-colors ${params.model === value
                ? 'border-accent/60 bg-accent/10 text-accent'
                : 'border-border text-secondary hover:text-accent'}`}
            >
              {value === 'ridge' ? 'Ridge 线性' : 'Boosting'}
            </button>
          ))}
        </div>

        <div className="grid grid-cols-2 gap-2">
          <NumberField label="持有天数（标签）" value={params.holding_days} onChange={v => setParam('holding_days', v)} title="T+1 开盘买入、持有 N 天后开盘卖出的收益" />
          <NumberField label="训练窗口（交易日）" value={params.train_window} onChange={v => setParam('train_window', v)} />
          <NumberField label="样本外窗口" value={params.oos_window} onChange={v => setParam('oos_window', v)} />
          <NumberField label="额外 embargo" value={params.embargo} onChange={v => setParam('embargo', v)} title="在标签窗口 purge 之外额外剔除的交易日" />
          <NumberField label="回溯天数" value={params.lookback_days} onChange={v => setParam('lookback_days', v)} />
          {params.model === 'ridge' ? (
            <NumberField label="Ridge alpha" value={params.ridge_alpha} onChange={v => setParam('ridge_alpha', v)} />
          ) : (
            <>
              <NumberField label="树数量" value={params.lgbm_trees} onChange={v => setParam('lgbm_trees', v)} />
              <NumberField label="叶子数" value={params.lgbm_leaves} onChange={v => setParam('lgbm_leaves', v)} />
              <NumberField label="学习率" value={params.lgbm_lr} onChange={v => setParam('lgbm_lr', v)} />
            </>
          )}
        </div>
        <label className="flex items-center gap-1.5 text-[11px] text-secondary">
          <input type="checkbox" checked={params.expanding} onChange={e => setParam('expanding', e.target.checked)} />
          扩展训练窗口（关闭则滚动窗口）
        </label>

        <div className="mt-1 border-t border-border pt-2">
          <FactorSourceToolbar
            state={filter}
            onChange={patchFilter}
            candidateCount={candidateCount}
            visibleCount={options.length}
            onAddCandidates={addCandidates}
            addDisabled={members.length >= MAX_MEMBERS}
            searchPlaceholder="搜索成员因子"
          />
          <div className="mt-1.5 max-h-52 space-y-1 overflow-y-auto pr-0.5">
            {lib.isLoading && <div className="py-3 text-center text-[10px] text-muted">因子库加载中…</div>}
            {!lib.isLoading && options.length === 0 && (
              <div className="py-5 text-center text-[10px] leading-relaxed text-muted">
                {filter.source === 'candidates'
                  ? '没有匹配的候选方案因子。可在右上角「候选方案」里查看，或切到「全部」来源。'
                  : '没有匹配的因子，换个关键词或来源试试。'}
              </div>
            )}
            {options.map(({ factor: item, meta }) => {
              const selected = members.includes(item.id)
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => toggle(item.id)}
                  disabled={!selected && members.length >= MAX_MEMBERS}
                  className={`flex w-full flex-col gap-0.5 rounded-btn border px-2 py-1.5 text-left text-[11px] transition-colors disabled:opacity-40 ${selected
                    ? 'border-accent/60 bg-accent/10 text-accent'
                    : 'border-border bg-surface text-secondary hover:border-accent/40'}`}
                >
                  <span className="flex min-w-0 items-center gap-1">
                    <span className="min-w-0 flex-1 truncate">
                      {item.label}
                      <span className="ml-1 font-mono text-[9px] text-muted">{item.id}</span>
                    </span>
                    {selected && <span aria-hidden>✓</span>}
                  </span>
                  {meta && (
                    <span className="flex flex-wrap items-center gap-1.5 text-[9px] text-muted">
                      <span className="rounded border border-cyan-400/30 bg-cyan-400/10 px-1 py-px text-cyan-400">
                        候选 · {STATUS_LABEL[meta.status]}
                      </span>
                      <span className="font-mono" title="检验时的 IC 均值">IC {formatIc(meta.icMean)}</span>
                      {meta.ir != null && <span className="font-mono">IR {meta.ir.toFixed(2)}</span>}
                    </span>
                  )}
                </button>
              )
            })}
          </div>
          <div className="mt-1 text-[10px] text-muted">已选 {members.length}/{MAX_MEMBERS} 个成员（至少 {MIN_MEMBERS} 个）</div>
        </div>

        <button
          type="button"
          onClick={() => start.mutate()}
          disabled={!canRun}
          className="inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-btn bg-accent px-3 text-xs font-medium text-white transition-colors hover:bg-accent/90 disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Play className="h-3.5 w-3.5" />
          {running ? '训练中…' : '运行合成并注册因子'}
        </button>
      </section>

      <section className="flex min-h-0 flex-col gap-3 overflow-y-auto rounded-card border border-border bg-surface/80 p-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-medium text-foreground">样本外检验</span>
          <span className="text-[10px] text-muted">
            标签 = T+1 开盘买入、持有 N 天开盘卖出；purged walk-forward；每折独立模型按 OOS 区间路由，历史不会被未来模型重算
          </span>
        </div>

        {running && (
          <div className="rounded-btn border border-accent/30 bg-accent/5 px-3 py-2 text-xs text-secondary">
            <div className="flex items-center justify-between">
              <span>{job.data?.message ?? '排队中'}</span>
              <span className="font-mono text-accent">{job.data?.progress ?? 0}%</span>
            </div>
            <div className="mt-2 h-1 overflow-hidden rounded-full bg-border">
              <div className="h-full bg-accent transition-all" style={{ width: `${job.data?.progress ?? 0}%` }} />
            </div>
          </div>
        )}
        {job.data?.status === 'error' && (
          <div className="rounded-btn border border-danger/40 px-3 py-2 text-xs text-danger">
            合成失败：{job.data.error}
          </div>
        )}

        {modelsMissing && (
          <div className="flex items-start gap-2 rounded-btn border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-warning">
            <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>
              本机缺少 {(result?.models_total ?? 0) - (result?.models_available ?? 0)}/{result?.models_total ?? 0} 个 fold 模型
              （常见于跨机器迁移：模型二进制不随私有 data 仓库同步）。缺失区间会输出 null，
              请在本机重新运行合成后再用于检验或回测。
            </span>
          </div>
        )}

        {metrics ? (
          <>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[
                { label: '合成 OOS RankIC', value: fmt(metrics.synthesis.ic_mean) },
                { label: '合成 ICIR', value: fmt(metrics.synthesis.ir, 3) },
                { label: '等权对照组 IC', value: fmt(metrics.baseline.ic_mean) },
                { label: 'IC 提升（绝对值）', value: fmt(Math.abs(metrics.synthesis.ic_mean) - Math.abs(metrics.baseline.ic_mean)) },
              ].map(card => (
                <div key={card.label} className="rounded-btn border border-border bg-base/40 px-2.5 py-2">
                  <div className="text-[10px] text-muted">{card.label}</div>
                  <div className="mt-0.5 font-mono text-base text-foreground">{card.value}</div>
                </div>
              ))}
            </div>
            <div className="rounded-btn border border-border bg-base/40 px-3 py-2 text-[11px] leading-relaxed text-secondary">
              {result?.id} · {result?.model_impl} · {metrics.n_folds} 折 · {metrics.n_oos_rows.toLocaleString()} 条样本外打分 ·
              {' '}方向默认按 OOS IC 符号设置。训练区间内调参全部算样本内，只有上面的样本外数字可用于决策。
              {onInspect && (
                <button type="button" onClick={() => onInspect(result?.id ?? '')} className="ml-2 text-accent hover:underline">
                  去「发现」页检验 →
                </button>
              )}
            </div>
            {detail.data?.folds?.length ? (
              <div className="overflow-x-auto rounded-btn border border-border">
                <table className="w-full text-left text-[11px]">
                  <thead className="bg-base/60 text-muted">
                    <tr>
                      <th className="px-2 py-1.5 font-medium">折</th>
                      <th className="px-2 py-1.5 font-medium">训练区间</th>
                      <th className="px-2 py-1.5 font-medium">样本外区间</th>
                      <th className="px-2 py-1.5 text-right font-medium">合成 IC</th>
                      <th className="px-2 py-1.5 text-right font-medium">等权 IC</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.data.folds.map(fold => (
                      <tr key={fold.index} className="border-t border-border">
                        <td className="px-2 py-1.5 font-mono text-muted">{fold.index + 1}</td>
                        <td className="px-2 py-1.5 font-mono text-secondary">{fold.train_start} ~ {fold.train_end}</td>
                        <td className="px-2 py-1.5 font-mono text-secondary">{fold.oos_start} ~ {fold.oos_end}</td>
                        <td className="px-2 py-1.5 text-right font-mono text-foreground">{fmt(fold.ic_mean)}</td>
                        <td className="px-2 py-1.5 text-right font-mono text-muted">{fmt(fold.baseline_ic_mean)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </>
        ) : (
          <div className="rounded-btn border border-dashed border-border px-3 py-8 text-center text-xs text-muted">
            还没有运行结果。选好成员因子后点「运行合成并注册因子」。
          </div>
        )}

        <div className="mt-1 border-t border-border pt-2">
          <div className="text-xs font-medium text-foreground">已保存的合成因子</div>
          {history.length === 0 ? (
            <div className="mt-1 text-[11px] text-muted">暂无记录。模型文件保存在本机 data 目录，迁移到其他电脑后需重新运行合成。</div>
          ) : (
            <div className="mt-1.5 space-y-1">
              {history.map((run: SynthesisRunSummary) => (
                <div key={run.id} className={`flex items-center gap-2 rounded-btn border px-2.5 py-1.5 ${selectedRun === run.id ? 'border-accent/60 bg-accent/5' : 'border-border bg-base/40'}`}>
                  <button type="button" onClick={() => setSelectedRun(run.id)} className="min-w-0 flex-1 truncate text-left text-[11px] text-secondary hover:text-accent">
                    {run.label} <span className="font-mono text-[10px] text-muted">{run.id}</span>
                    <span className="ml-1.5 text-[10px] text-muted">{run.model_impl} · {run.n_folds} 折 · OOS IC {fmt(run.metrics?.synthesis?.ic_mean)}</span>
                    {(run.models_total ?? 0) > 0 && run.models_available < run.models_total && (
                      <span className="ml-1.5 text-[10px] text-warning">模型 {run.models_available}/{run.models_total} 可用</span>
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={() => { setBlockedDelete(null); remove.mutate({ id: run.id, force: false }) }}
                    title="删除合成记录与因子"
                    aria-label={`删除 ${run.id}`}
                    className="text-muted hover:text-danger"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>

        {blockedDelete && (
          <div className="rounded-btn border border-danger/40 bg-danger/10 px-3 py-2 text-[11px] leading-relaxed text-danger">
            <div className="font-medium">该合成因子仍被以下对象引用，删除后相关策略/复合因子将无法计算：</div>
            <div className="mt-1 font-mono text-[10px] break-all">{blockedDelete.references.join('、')}</div>
            <div className="mt-2 flex items-center gap-2">
              <button
                type="button"
                onClick={() => remove.mutate({ id: blockedDelete.id, force: true })}
                disabled={remove.isPending}
                className="rounded-btn bg-danger px-2.5 py-1 text-[11px] font-medium text-white disabled:opacity-40"
              >
                {remove.isPending ? '删除中…' : '仍要强制删除'}
              </button>
              <button type="button" onClick={() => setBlockedDelete(null)} className="text-[11px] text-secondary hover:text-foreground">
                收起
              </button>
            </div>
          </div>
        )}

        <div className="space-y-1 text-[10px] leading-relaxed text-muted">
          <div>合成结果注册为 <span className="font-mono">cf_ml_*</span> 因子，可在策略评分、「发现」页、回测中像普通因子一样引用；回测建仓请选「次日开盘」。</div>
          <div>只有 fold 的样本外区间会输出打分（预热期、purge、embargo 与无标签尾段均为 null），检验/回测的起始日期建议设在首个 OOS 区间之后。</div>
          <div>walk-forward 需要足够长的历史：训练窗口 + purge + 若干折 OOS。本地仅约一年日 K 时默认参数可得 3 折；建议同步 ≥ 2 年历史后再做正式结论。</div>
          <div>截面百分位特征按当前股票池当日重算；若回测股票池与训练时的全市场不同，特征值会有细微差异（同一日截面口径，不含未来信息）。</div>
          <div>这里只做监督学习拟合与样本外检验，不代表实盘收益。仍需检查分年度稳定性、行业/市值中性化、换手与成本。</div>
        </div>
      </section>
    </div>
  )
}
