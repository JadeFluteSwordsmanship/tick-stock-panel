/** 因子选择器共用筛选条: 来源 / 状态 / 排序 / 一键加入候选方案因子。 */
import { BookmarkCheck, Search, Sparkles } from 'lucide-react'
import {
  type FactorFilterState,
  SOURCE_OPTIONS,
  SORT_OPTIONS,
  STATUS_OPTIONS,
} from './factorSourceFilter'

const INPUT_CLS = 'w-full rounded-input border border-border bg-surface px-2.5 py-1.5 text-xs focus:border-accent focus:outline-none'
const SELECT_CLS = 'h-7 min-w-0 rounded-input border border-border bg-surface px-1.5 text-[10px] text-secondary focus:border-accent focus:outline-none'

export function FactorSourceToolbar({
  state,
  onChange,
  candidateCount,
  visibleCount,
  onAddCandidates,
  addDisabled = false,
  searchPlaceholder = '搜索因子 / 候选名 / 分组',
}: {
  state: FactorFilterState
  onChange: (patch: Partial<FactorFilterState>) => void
  /** 候选方案中已注册且可加入组合的因子数 */
  candidateCount: number
  visibleCount: number
  onAddCandidates?: () => void
  addDisabled?: boolean
  searchPlaceholder?: string
}) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center gap-1.5">
        <Search className="h-3.5 w-3.5 shrink-0 text-muted" />
        <input
          type="text"
          value={state.keyword}
          onChange={event => onChange({ keyword: event.target.value })}
          placeholder={searchPlaceholder}
          aria-label={searchPlaceholder}
          className={INPUT_CLS}
        />
      </div>

      <div className="flex flex-wrap items-center gap-1" role="group" aria-label="因子来源">
        {SOURCE_OPTIONS.map(option => (
          <button
            key={option.value}
            type="button"
            onClick={() => onChange({ source: option.value })}
            aria-pressed={state.source === option.value}
            title={option.value === 'candidates'
              ? '只看发现页挖掘后加入候选方案的因子 (带 IC/IR 与状态)'
              : undefined}
            className={`inline-flex items-center gap-1 rounded-btn border px-1.5 py-0.5 text-[10px] font-medium transition-colors ${state.source === option.value
              ? 'border-accent/60 bg-accent/10 text-accent'
              : 'border-border text-secondary hover:border-accent/40 hover:text-accent'
            }`}
          >
            {option.value === 'candidates' && <BookmarkCheck className="h-3 w-3" />}
            {option.label}
            {option.value === 'candidates' && candidateCount > 0 && (
              <span className="font-mono text-[9px] opacity-70">{candidateCount}</span>
            )}
          </button>
        ))}
      </div>

      <div className="flex items-center gap-1.5">
        <select
          value={state.sort}
          onChange={event => onChange({ sort: event.target.value as FactorFilterState['sort'] })}
          aria-label="候选因子排序"
          className={`${SELECT_CLS} flex-1`}
        >
          {SORT_OPTIONS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
        <select
          value={state.statusFilter}
          onChange={event => onChange({ statusFilter: event.target.value as FactorFilterState['statusFilter'] })}
          aria-label="候选状态筛选"
          disabled={state.source !== 'candidates'}
          title={state.source !== 'candidates' ? '切到「候选方案」来源后可用' : undefined}
          className={`${SELECT_CLS} flex-1 disabled:opacity-40`}
        >
          {STATUS_OPTIONS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
      </div>

      {onAddCandidates && (
        <button
          type="button"
          onClick={onAddCandidates}
          disabled={addDisabled || candidateCount === 0}
          title="把当前筛选下的候选方案因子按 |IC| 从高到低加入 (等权), 最多补足到成员上限"
          className="inline-flex h-7 w-full items-center justify-center gap-1.5 rounded-btn border border-accent/40 px-2 text-[10px] font-medium text-accent transition-colors hover:bg-accent/10 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <Sparkles className="h-3 w-3" />
          按 |IC| 加入候选方案因子
        </button>
      )}

      <div className="text-right text-[10px] text-muted">
        {state.source === 'candidates' && candidateCount === 0
          ? '候选方案里还没有可用因子；在「发现」页检验后点「加入候选」'
          : `当前显示 ${visibleCount} 个因子`}
      </div>
    </div>
  )
}
