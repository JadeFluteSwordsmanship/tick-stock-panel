import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Combine, Save } from 'lucide-react'
import { toast } from '@/components/Toast'
import { api } from '@/lib/api'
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

const INPUT_CLS = 'w-full rounded-input border border-border bg-surface px-2.5 py-1.5 text-xs focus:border-accent focus:outline-none'
const MAX_MEMBERS = 8
const NO_MEMBERS: string[] = []

type WeightMode = 'manual' | 'equal'

/** 候选方案对话框「等权组合」跳转时预填的成员 (最多 MAX_MEMBERS 个)。 */
function initialMemberMap(ids: string[]): Record<string, number> {
  return Object.fromEntries(ids.filter(Boolean).slice(0, MAX_MEMBERS).map(id => [id, 1]))
}

export function FactorComposite({
  onOpenSynthesis,
  initialMembers = NO_MEMBERS,
}: {
  onOpenSynthesis?: () => void
  initialMembers?: string[]
}) {
  const [filter, setFilter] = useState<FactorFilterState>({
    ...DEFAULT_FILTER,
    source: initialMembers.length > 0 ? 'candidates' : 'all',
  })
  const [members, setMembers] = useState<Record<string, number>>(() => initialMemberMap(initialMembers))
  const [mode, setMode] = useState<WeightMode>('equal')
  const [label, setLabel] = useState(initialMembers.length > 0 ? '候选方案等权组合' : '')
  const [saveId, setSaveId] = useState('')
  const memberList = Object.entries(members)
  const presetApplied = useRef(false)

  const queryClient = useQueryClient()
  const lib = useQuery({
    queryKey: QK.factorLibrary('all'),
    queryFn: () => api.factorLibrary(),
    staleTime: 60_000,
  })
  // 发现页「加入候选」的产物: 同一 QueryKey 与候选方案对话框共享缓存。
  const candidates = useQuery({ queryKey: QK.researchCandidates, queryFn: api.researchCandidates })
  const save = useMutation({
    mutationFn: () => api.factorCompositeCreate({
      id: saveId.trim() || undefined,
      label: label.trim(),
      members,
    }),
    onSuccess: data => {
      toast(`已注册复合因子 ${data.id} (v${data.version})，策略评分中可直接引用`, 'success')
      void queryClient.invalidateQueries({ queryKey: ['factors-library'] })
      setMembers({})
      setLabel('')
      setSaveId('')
    },
    onError: (error: Error) => toast(`保存失败 · ${error.message}`, 'error'),
  })

  const factors = lib.data?.factors ?? []
  const candidateMeta = useMemo(
    () => buildCandidateMeta(candidates.data?.items ?? []),
    [candidates.data],
  )
  const composableIds = useMemo(
    () => new Set(factors.filter(isComposable).map(item => item.id)),
    [factors],
  )
  // 只统计候选方案里「现在还能用」的因子, 避免归档/删除后计数虚高。
  const candidateCount = useMemo(
    () => [...candidateMeta.values()].filter(meta => composableIds.has(meta.id)).length,
    [candidateMeta, composableIds],
  )
  const options = useMemo(
    () => filterFactorOptions(factors, filter, candidateMeta),
    [factors, filter, candidateMeta],
  )

  // 候选方案对话框可能传来已归档/已删除的 id: 因子库加载完成后按注册表过滤一次。
  // 只在首次加载时应用 (路由切换换预置时组件会由 key 强制重挂载)。
  useEffect(() => {
    if (presetApplied.current || initialMembers.length === 0 || lib.isLoading) return
    presetApplied.current = true
    const valid = initialMembers.filter(id => composableIds.has(id)).slice(0, MAX_MEMBERS)
    setMembers(initialMemberMap(valid))
    if (valid.length > 0) setMode('equal')
  }, [initialMembers, lib.isLoading, composableIds])

  const patchFilter = (patch: Partial<FactorFilterState>) =>
    setFilter(current => ({ ...current, ...patch }))
  const addCandidates = () => {
    const remaining = MAX_MEMBERS - memberList.length
    if (remaining <= 0) return
    const fresh = options.filter(option => !(option.factor.id in members))
    const ids = candidateIdsByIc(fresh, remaining)
    if (ids.length === 0) return
    setMembers(current => ({
      ...current,
      ...Object.fromEntries(ids.map(id => [id, 1])),
    }))
    setMode('equal')
  }

  const effectiveWeights = mode === 'equal'
    ? Object.fromEntries(memberList.map(([id]) => [id, 1 / Math.max(memberList.length, 1)]))
    : members

  const toggleMember = (id: string) => {
    setMembers(current => {
      const next = { ...current }
      if (id in next) delete next[id]
      else if (Object.keys(next).length < MAX_MEMBERS) next[id] = 1
      return next
    })
  }
  const setWeight = (id: string, weight: number) => {
    setMembers(current => ({ ...current, [id]: weight }))
  }
  const weightSum = Object.values(effectiveWeights).reduce((left, right) => left + right, 0)

  const labelOf = (id: string) => factors.find(item => item.id === id)?.label ?? id

  return (
    <div className="grid h-full min-h-0 grid-cols-1 gap-3 overflow-hidden xl:grid-cols-[20rem_minmax(0,1fr)]">
      <section className="flex min-h-0 flex-col gap-2 overflow-hidden rounded-card border border-border bg-surface/80 p-3">
        <FactorSourceToolbar
          state={filter}
          onChange={patchFilter}
          candidateCount={candidateCount}
          visibleCount={options.length}
          onAddCandidates={addCandidates}
          addDisabled={memberList.length >= MAX_MEMBERS}
          searchPlaceholder="搜索因子加入组合"
        />
        <div className="min-h-0 flex-1 space-y-1 overflow-y-auto pr-0.5">
          {lib.isLoading && <div className="py-4 text-center text-[10px] text-muted">因子库加载中…</div>}
          {!lib.isLoading && options.length === 0 && (
            <div className="py-6 text-center text-[10px] leading-relaxed text-muted">
              {filter.source === 'candidates'
                ? '没有匹配的候选方案因子。可在右上角「候选方案」里查看，或切到「全部」来源。'
                : '没有匹配的因子，换个关键词或来源试试。'}
            </div>
          )}
          {options.map(({ factor: item, meta }) => {
            const selected = item.id in members
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => toggleMember(item.id)}
                disabled={!selected && memberList.length >= MAX_MEMBERS}
                className={`flex w-full flex-col gap-0.5 rounded-btn border px-2 py-1.5 text-left text-[11px] transition-colors disabled:opacity-40 ${selected
                  ? 'border-accent/60 bg-accent/10 text-accent'
                  : 'border-border bg-surface text-secondary hover:border-accent/40'
                }`}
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
                    {meta.ir != null && (
                      <span className="font-mono" title="检验时的 IR">IR {meta.ir.toFixed(2)}</span>
                    )}
                  </span>
                )}
                {!meta && item.kind === 'custom' && (
                  <span className="text-[9px] text-muted">
                    自定义{item.status === 'draft' ? ' · 草稿' : ''}
                  </span>
                )}
              </button>
            )
          })}
        </div>
        <div className="border-t border-border pt-1.5 text-[10px] text-muted">
          已选 {memberList.length}/{MAX_MEMBERS} 个成员；点击已选成员可移除。
        </div>
      </section>

      <section className="flex min-h-0 flex-col gap-3 overflow-y-auto rounded-card border border-border bg-surface/80 p-3">
        <div className="flex items-center gap-2">
          <Combine className="h-4 w-4 text-accent" />
          <span className="text-sm font-medium text-foreground">组合因子构建器</span>
          <span className="text-[10px] text-muted">值 = Σ 权重 × 截面 z 分(成员)；内置 / 自定义因子均可加入；注册后策略评分与「发现」页可用</span>
        </div>

        {memberList.length === 0 ? (
          <div className="rounded-btn border border-dashed border-border px-3 py-8 text-center text-xs leading-relaxed text-muted">
            从左侧选择 2~{MAX_MEMBERS} 个因子开始构建组合。<br />
            想用挖掘出的有效因子？点左侧「候选方案」来源，或在右上角候选方案里勾选后一键建组合。
          </div>
        ) : (
          <>
            <div className="flex items-center gap-1.5 text-[11px]">
              <span className="text-muted">权重方式</span>
              {(['equal', 'manual'] as WeightMode[]).map(value => (
                <button
                  key={value}
                  type="button"
                  onClick={() => setMode(value)}
                  className={`rounded-btn border px-2 py-0.5 font-medium transition-colors ${mode === value
                    ? 'border-accent/60 bg-accent/10 text-accent'
                    : 'border-border text-secondary hover:text-accent'
                  }`}
                >
                  {value === 'equal' ? '均等' : '手动'}
                </button>
              ))}
              {mode === 'manual' && (
                <span className="text-muted">当前权重和 {weightSum.toFixed(2)}（按比例归一使用）</span>
              )}
            </div>
            <div className="space-y-1.5">
              {memberList.map(([id, rawWeight]) => (
                <div key={id} className="flex items-center gap-2 rounded-btn border border-border bg-base/40 px-2.5 py-1.5">
                  <span className="min-w-0 flex-1 truncate text-xs text-foreground">
                    {labelOf(id)} <span className="font-mono text-[10px] text-muted">{id}</span>
                  </span>
                  {mode === 'manual' ? (
                    <>
                      <input
                        type="number"
                        step="0.1"
                        min="0.1"
                        value={rawWeight}
                        onChange={event => setWeight(id, Math.max(0.1, Number(event.target.value) || 0.1))}
                        className="w-20 rounded-input border border-border bg-surface px-2 py-1 text-right font-mono text-xs"
                        aria-label={`${labelOf(id)} 权重`}
                      />
                      <button type="button" onClick={() => toggleMember(id)} className="text-[10px] text-muted hover:text-danger">移除</button>
                    </>
                  ) : (
                    <span className="font-mono text-xs text-secondary">{(1 / memberList.length).toFixed(3)}</span>
                  )}
                </div>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <input type="text" value={label} onChange={event => setLabel(event.target.value)} placeholder="组合名称 (必填)" className={`${INPUT_CLS} h-8 w-40`} />
              <input type="text" value={saveId} onChange={event => setSaveId(event.target.value)} placeholder="id (可空, cf_ 前缀)" className={`${INPUT_CLS} h-8 w-44 font-mono`} />
              <button
                type="button"
                onClick={() => save.mutate()}
                disabled={!label.trim() || memberList.length < 2 || save.isPending}
                className="inline-flex h-8 items-center gap-1.5 rounded-btn bg-accent px-3 text-xs font-medium text-white transition-colors hover:bg-accent/90 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Save className="h-3.5 w-3.5" />
                {save.isPending ? '保存中…' : '注册复合因子'}
              </button>
            </div>
            <div className="space-y-1 text-[10px] leading-relaxed text-muted">
              <div>
                注册后复合因子进入注册表（因子库可见）；在策略编辑的评分配置中直接引用即可完成研究线→交易线接入，
                「发现」页可像普通因子一样检验组合。ICIR 自动权重模式将随 metrics 历史数据积累后开放。
              </div>
              <div>
                注意：这里是<strong className="font-medium text-secondary">规则的线性加权</strong>（权重由你手动或均等指定），
                权重不是用未来收益拟合出来的。草稿态自定义因子可加入，但建议先在「发现」页完成检验再用于策略。
              </div>
              {onOpenSynthesis && (
                <div>
                  想让模型从未来收益里学权重、并拿样本外 IC 检验？
                  <button type="button" onClick={onOpenSynthesis} className="ml-1 text-accent hover:underline">
                    去「合成研究」（Ridge / Boosting）→
                  </button>
                </div>
              )}
            </div>
          </>
        )}
      </section>
    </div>
  )
}
