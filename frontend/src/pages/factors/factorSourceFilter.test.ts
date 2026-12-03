/**
 * 「候选方案」筛选纯函数回归 — 因子组合与合成研究共用这段口径。
 * 重点: 候选方案里的因子必须能被单独筛出来, 且按 |IC| / |IR| 排序时
 * 负 IC 因子不能因为符号被排到最后。
 */
import { expect, it } from 'vitest'
import type {
  FactorLibraryItem,
  ResearchCandidate,
  ResearchCandidateStatus,
} from '@/lib/api'
import {
  DEFAULT_FILTER,
  type CandidateMeta,
  buildCandidateMeta,
  candidateIdsByIc,
  filterFactorOptions,
  formatIc,
  isComposable,
  statusMatches,
} from './factorSourceFilter'

function factor(id: string, kind: FactorLibraryItem['kind'], archived = false): FactorLibraryItem {
  return {
    id,
    label: `因子 ${id}`,
    group: '量价',
    kind,
    archived,
  } as unknown as FactorLibraryItem
}

function candidate(
  sourceId: string,
  icMean: number | null,
  ir: number | null,
  status: ResearchCandidateStatus = 'pending',
  kind: ResearchCandidate['kind'] = 'factor',
  name = `候选 ${sourceId}`,
): ResearchCandidate {
  return {
    id: `c_${sourceId}_${status}`,
    kind,
    name,
    source_id: sourceId,
    config: {},
    metrics: {
      ...(icMean == null ? {} : { ic_mean: icMean }),
      ...(ir == null ? {} : { ir }),
    },
    data_as_of: null,
    status,
    created_at: '',
    updated_at: '',
  }
}

const FACTORS = [
  factor('base_a', 'base'),
  factor('base_b', 'virtual'),
  factor('uf_a', 'custom'),
  factor('uf_b', 'custom'),
  factor('uf_archived', 'custom', true),
  factor('cf_old', 'composite'),
  factor('cf_ml_old', 'synthesis'),
]

it('buildCandidateMeta 丢弃策略候选, 同一因子保留 |IC| 最大的检验', () => {
  const map = buildCandidateMeta([
    candidate('uf_a', 0.02, 0.2),
    candidate('uf_a', -0.06, -0.5, 'validated'),
    candidate('uf_b', 0.04, 0.4),
    candidate('base_a', 0.09, 0.9, 'pending', 'strategy'),
    { ...candidate('base_b', 0.01, 0.1), source_id: '' },
  ])
  expect([...map.keys()].sort()).toEqual(['uf_a', 'uf_b'])
  expect(map.get('uf_a')).toMatchObject({ icMean: -0.06, ir: -0.5, status: 'validated' })
  expect(map.get('uf_b')?.name).toBe('候选 uf_b')
})

it('statusMatches 覆盖有效 / 已验证 / 待验证 / 全部', () => {
  const meta = {
    id: 'uf_a', name: '候选 A', status: 'pending', icMean: 0.02, ir: 0.2, dataAsOf: null,
  } satisfies CandidateMeta
  expect(statusMatches(meta, 'effective')).toBe(true)
  expect(statusMatches(meta, 'pending')).toBe(true)
  expect(statusMatches(meta, 'validated')).toBe(false)
  expect(statusMatches(meta, 'all')).toBe(true)
  expect(statusMatches({ ...meta, status: 'rejected' }, 'effective')).toBe(false)
  expect(statusMatches({ ...meta, status: 'rejected' }, 'all')).toBe(true)
})

it('isComposable 排除归档 / 复合 / 合成因子', () => {
  const ids = FACTORS.filter(isComposable).map(item => item.id)
  expect(ids).toEqual(['base_a', 'base_b', 'uf_a', 'uf_b'])
})

it('默认来源把候选方案因子置顶, 候选方案来源按状态过滤', () => {
  const meta = buildCandidateMeta([
    candidate('uf_a', 0.03, 0.3, 'pending'),
    candidate('uf_b', -0.05, -0.5, 'validated'),
    candidate('base_a', 0.02, 0.2, 'rejected'),
  ])
  const all = filterFactorOptions(FACTORS, DEFAULT_FILTER, meta)
  // 默认顺序把「在候选方案里有记录」的因子置顶 (含状态为已排除的), 组内保持注册表顺序
  expect(all.map(row => row.factor.id)).toEqual(['base_a', 'uf_a', 'uf_b', 'base_b'])

  const effective = filterFactorOptions(FACTORS, {
    ...DEFAULT_FILTER, source: 'candidates', statusFilter: 'effective',
  }, meta)
  expect(effective.map(row => row.factor.id)).toEqual(['uf_a', 'uf_b'])

  const validated = filterFactorOptions(FACTORS, {
    ...DEFAULT_FILTER, source: 'candidates', statusFilter: 'validated',
  }, meta)
  expect(validated.map(row => row.factor.id)).toEqual(['uf_b'])

  const withRejected = filterFactorOptions(FACTORS, {
    ...DEFAULT_FILTER, source: 'candidates', statusFilter: 'all',
  }, meta)
  expect(withRejected.map(row => row.factor.id)).toEqual(['base_a', 'uf_a', 'uf_b'])
})

it('来源 / 关键词 / 排序口径正确', () => {
  const meta = buildCandidateMeta([
    candidate('uf_a', -0.08, 0.21, 'pending', 'factor', '负IC动量'),
    candidate('uf_b', 0.03, -0.92, 'pending'),
    candidate('base_b', 0.05, 0.45, 'pending'),
  ])
  expect(filterFactorOptions(FACTORS, { ...DEFAULT_FILTER, source: 'custom' }, meta)
    .map(row => row.factor.id)).toEqual(['uf_a', 'uf_b'])
  expect(filterFactorOptions(FACTORS, { ...DEFAULT_FILTER, source: 'base' }, meta)
    .map(row => row.factor.id)).toEqual(['base_b', 'base_a']) // base_b 在候选方案里 → 置顶
  expect(filterFactorOptions(FACTORS, { ...DEFAULT_FILTER, source: 'candidates', keyword: '负IC动量' }, meta)
    .map(row => row.factor.id)).toEqual(['uf_a'])

  expect(filterFactorOptions(FACTORS, { ...DEFAULT_FILTER, source: 'candidates', sort: 'ic' }, meta)
    .map(row => row.factor.id)).toEqual(['uf_a', 'base_b', 'uf_b'])
  expect(filterFactorOptions(FACTORS, { ...DEFAULT_FILTER, source: 'candidates', sort: 'ir' }, meta)
    .map(row => row.factor.id)).toEqual(['uf_b', 'base_b', 'uf_a'])
})

it('candidateIdsByIc 按 |IC| 降序、尊重上限且忽略非候选', () => {
  const meta = buildCandidateMeta([
    candidate('uf_a', -0.08, 0.2),
    candidate('uf_b', 0.03, 0.3),
    candidate('base_b', 0.05, 0.4),
  ])
  const options = filterFactorOptions(FACTORS, DEFAULT_FILTER, meta)
  expect(candidateIdsByIc(options, 2)).toEqual(['uf_a', 'base_b'])
  expect(candidateIdsByIc(options, 0)).toEqual([])
  expect(candidateIdsByIc(options, 99)).toEqual(['uf_a', 'base_b', 'uf_b'])
})

it('formatIc 保留符号并容忍缺失值', () => {
  expect(formatIc(0.0315)).toBe('+0.0315')
  expect(formatIc(-0.0657)).toBe('-0.0657')
  expect(formatIc(null)).toBe('—')
})
