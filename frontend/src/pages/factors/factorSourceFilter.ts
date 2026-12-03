/**
 * 因子选择器的数据口径 — 「因子组合」与「合成研究」共用。
 *
 * 痛点: 发现页挖掘出的有效因子保存在候选方案 (kind=factor, 带 ic_mean/ir/状态),
 * 但两个创建页以前只平铺全量因子库 (本机 120+ 个), 既不能「只看候选方案」,
 * 也不能按研究指标排序, 有效因子被淹没。这里把候选方案作为一等筛选来源。
 *
 * 纯函数, 不依赖 React/网络, 便于离线回归。
 */
import type {
  FactorLibraryItem,
  ResearchCandidate,
  ResearchCandidateStatus,
} from '@/lib/api'

/** 可作为组合/合成成员的因子类型; 归档、复合、ML 合成因子都不作为新组合输入。 */
const COMPOSABLE_KINDS = new Set<string>(['base', 'virtual', 'custom'])

export type FactorSource = 'all' | 'candidates' | 'custom' | 'base'
export type FactorSort = 'default' | 'ic' | 'ir'
/** effective = 待验证 + 已验证 (排除「已排除」); all 含已排除。 */
export type CandidateStatusFilter = 'effective' | 'validated' | 'pending' | 'all'

export interface CandidateMeta {
  id: string
  name: string
  status: ResearchCandidateStatus
  icMean: number | null
  ir: number | null
  dataAsOf: string | null
}

export interface FactorOption {
  factor: FactorLibraryItem
  /** 在候选方案里存在时带指标; 否则为 null */
  meta: CandidateMeta | null
}

export interface FactorFilterState {
  source: FactorSource
  sort: FactorSort
  statusFilter: CandidateStatusFilter
  keyword: string
}

export const DEFAULT_FILTER: FactorFilterState = {
  source: 'all',
  sort: 'default',
  statusFilter: 'effective',
  keyword: '',
}

export const SOURCE_OPTIONS: { value: FactorSource; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'candidates', label: '候选方案' },
  { value: 'custom', label: '自定义' },
  { value: 'base', label: '内置' },
]

export const SORT_OPTIONS: { value: FactorSort; label: string }[] = [
  { value: 'default', label: '默认顺序' },
  { value: 'ic', label: '|IC| 高→低' },
  { value: 'ir', label: '|IR| 高→低' },
]

export const STATUS_OPTIONS: { value: CandidateStatusFilter; label: string }[] = [
  { value: 'effective', label: '有效候选' },
  { value: 'validated', label: '仅已验证' },
  { value: 'pending', label: '仅待验证' },
  { value: 'all', label: '全部状态' },
]

function numeric(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

export function isComposable(factor: FactorLibraryItem): boolean {
  return COMPOSABLE_KINDS.has(factor.kind) && !factor.archived
}

/**
 * 候选方案 → 因子 id 的指标映射。只取因子候选; 同一因子被多次保存时保留
 * |IC| 最大的那条 (研究价值最高), 避免旧结果覆盖更有效的检验。
 */
export function buildCandidateMeta(items: ResearchCandidate[]): Map<string, CandidateMeta> {
  const map = new Map<string, CandidateMeta>()
  for (const item of items) {
    if (item.kind !== 'factor' || !item.source_id) continue
    const meta: CandidateMeta = {
      id: item.source_id,
      name: item.name,
      status: item.status,
      icMean: numeric(item.metrics?.ic_mean),
      ir: numeric(item.metrics?.ir),
      dataAsOf: item.data_as_of,
    }
    const previous = map.get(item.source_id)
    if (!previous || Math.abs(meta.icMean ?? 0) > Math.abs(previous.icMean ?? 0)) {
      map.set(item.source_id, meta)
    }
  }
  return map
}

export function statusMatches(meta: CandidateMeta, filter: CandidateStatusFilter): boolean {
  if (filter === 'all') return true
  if (filter === 'effective') return meta.status !== 'rejected'
  return meta.status === filter
}

/** 全部来源下把候选方案因子置顶 (稳定排序, 其余保持注册表顺序)。 */
export function filterFactorOptions(
  factors: FactorLibraryItem[],
  state: FactorFilterState,
  candidateMeta: Map<string, CandidateMeta>,
): FactorOption[] {
  const keyword = state.keyword.trim().toLowerCase()
  let rows: FactorOption[] = factors
    .filter(isComposable)
    .map(factor => ({ factor, meta: candidateMeta.get(factor.id) ?? null }))

  if (state.source === 'candidates') {
    rows = rows.filter(row => row.meta !== null && statusMatches(row.meta!, state.statusFilter))
  } else if (state.source === 'custom') {
    rows = rows.filter(row => row.factor.kind === 'custom')
  } else if (state.source === 'base') {
    rows = rows.filter(row => row.factor.kind === 'base' || row.factor.kind === 'virtual')
  }

  if (keyword) {
    rows = rows.filter(row => {
      const metaName = row.meta?.name ?? ''
      return `${row.factor.id} ${row.factor.label} ${row.factor.group} ${metaName}`
        .toLowerCase()
        .includes(keyword)
    })
  }

  if (state.sort === 'ic' || state.sort === 'ir') {
    const magnitude = (row: FactorOption) => {
      if (!row.meta) return -1
      const value = state.sort === 'ic' ? row.meta.icMean : row.meta.ir
      return value == null ? -1 : Math.abs(value)
    }
    rows = [...rows].sort((left, right) => magnitude(right) - magnitude(left))
  } else {
    // 默认顺序也把候选方案中的因子提到最前, 不用切筛选就能看到研究过的因子。
    rows = [...rows].sort(
      (left, right) => Number(right.meta !== null) - Number(left.meta !== null),
    )
  }
  return rows
}

/** 「按 |IC| 加入」: 尊重当前筛选结果, 只取候选方案因子, 最多 limit 个。 */
export function candidateIdsByIc(options: FactorOption[], limit: number): string[] {
  return [...options]
    .filter(row => row.meta !== null)
    .sort((left, right) => Math.abs(right.meta!.icMean ?? 0) - Math.abs(left.meta!.icMean ?? 0))
    .slice(0, Math.max(0, limit))
    .map(row => row.factor.id)
}

export function formatIc(value: number | null): string {
  return value == null ? '—' : `${value >= 0 ? '+' : ''}${value.toFixed(4)}`
}

export const STATUS_LABEL: Record<ResearchCandidateStatus, string> = {
  pending: '待验证',
  validated: '已验证',
  rejected: '已排除',
}
