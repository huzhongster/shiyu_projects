import service from '@/utils/request'
import { unwrapData } from '@/utils/payload'

/**
 * 质量运营接口（`/api/v1/quality/ops/*`）。
 *
 * 后端返回的是业务结论：首测/最终/复测、首测/末次拧紧、焊接参数分箱、
 * 涂胶规格限错配。前端只做格式化，不自行推导合格率。
 */

export interface QualityWindow {
  start: string
  stop: string
  seconds: number
  hours: number
  days: number
}

export interface QualityOpsOverview {
  window: QualityWindow
  eol: {
    packs: number | null
    fpy: number | null
    finalYield: number | null
    retestRate: number | null
    firstNg: number | null
  }
  screw: {
    points: number | null
    pointFirstPass: number | null
    pointFinalPass: number | null
    packFirstPass: number | null
    firstNgPacks: number | null
  }
  welding: {
    packs: number | null
    pointNgRate: number | null
    finalNgPackRate: number | null
    finalNgPacks: number | null
  }
  glue: {
    packs: number | null
    ngRate: number | null
    specMismatch: boolean
  }
  quality: { empty: boolean }
}

export interface EolQuality {
  window: QualityWindow
  filters: Record<string, string>
  kpis: {
    tests: number
    packs: number
    firstOk: number
    firstNg: number
    finalOk: number
    finalNg: number
    retestPacks: number
    ngTests: number
    fpy: number | null
    finalYield: number | null
    retestRate: number | null
    firstNgRate: number | null
  }
  trend: Array<{
    date: string
    tests: number
    ngTests: number
    packs: number
    firstOk: number
    firstNg: number
    finalOk: number
    finalNg: number
    fpy: number | null
    finalYield: number | null
  }>
  ngByProgram: Array<{ program: string; description: string; count: number; packs: number }>
  ngByProduct: Array<{ key: string; tests: number; packs: number }>
  ngByWorkOrder: Array<{ key: string; tests: number; packs: number }>
  recentNg: Array<{
    packCode: string
    testResult: string
    startTime: string
    endTime: string
    workOrder: string
    product: string
    station: string
    programNo: string
    failedPrograms: string[]
  }>
  recovery: { firstNgToOk: number; firstNgToNg: number }
  quality: { empty: boolean; rows: number; packs: number; truncated: boolean; note: string }
}

export interface ScrewQuality {
  window: QualityWindow
  filters: Record<string, string>
  kpis: {
    rows: number
    packs: number
    positions: number
    ngRows: number
    points: number
    firstNgPoints: number
    finalNgPoints: number
    firstNgPacks: number
    finalNgPacks: number
    pointFirstPass: number | null
    pointFinalPass: number | null
    packFirstPass: number | null
    pointFirstNgRate: number | null
  }
  byStation: Array<{ station: string; points: number; ngPoints: number; ngPacks: number }>
  byPosition: Array<{
    station: string
    position: number
    processName: string
    points: number
    ngPoints: number
    ngPacks: number
  }>
  retryDistribution: Array<{ attempts: number; points: number }>
  parameterStats: Record<
    string,
    { n: number; torque: { avg: number; min: number; max: number }; angle: { avg: number; min: number; max: number } }
  >
  quality: { empty: boolean; truncated: boolean; note: string }
}

export interface WeldingQuality {
  window: QualityWindow
  filters: Record<string, string>
  kpis: {
    tests: number
    packs: number
    ok: number
    ng: number
    unknown: number
    points: number
    firstNgPoints: number
    finalNgPoints: number
    firstNgPacks: number
    finalNgPacks: number
    pointNgRate: number | null
    finalNgPackRate: number | null
  }
  parameterStats: Record<
    string,
    {
      label: string
      ok: { n: number; mean: number | null; min: number | null; max: number | null; p5: number | null; p50: number | null; p95: number | null }
      ng: { n: number; mean: number | null; min: number | null; max: number | null; p5: number | null; p50: number | null; p95: number | null }
      bins: Array<{ label: string; low: number; high: number; packs: number; ngPacks: number; ngRate: number | null }>
    }
  >
  riskPacks: Array<{
    packCode: string
    finalNg: number
    firstNg: number
    firstNgPoints: number
    finalNgPoints: number
    points: number
    outerPower: number | null
    defocus: number | null
    speed: number | null
    gasFlow: number | null
  }>
  coverage: { testPacks: number; parameterPacks: number; joinedPacks: number; note: string }
  quality: { empty: boolean; truncated: boolean; note: string }
}

export interface GlueWindow {
  window: QualityWindow
  filters: Record<string, string>
  kpis: { rows: number; packs: number; ok: number; ng: number; ngRate: number | null }
  parameters: Record<
    string,
    { label: string; unit: string; avg: number; min: number; max: number }
  >
  byStation: Array<{
    station: string
    rows: number
    packs: number
    ng: number
    volumeAvg: number | null
    widthAvg: number | null
    ratioAvg: number | null
    speedAvg: number | null
  }>
  specChecks: Array<{
    column: string
    lsl: number | null
    usl: number | null
    target: number | null
    unit: string
    note: string
    total: number
    outside: number
    outsideRate: number | null
    mismatch: boolean
  }>
  specMismatch: boolean
  quality: { empty: boolean; truncated: boolean; note: string }
}

export interface QualityOpsQuery {
  window?: string
  start?: string
  stop?: string
  station?: string
  product?: string
  work_order?: string
}

export const getQualityOpsOverview = async (params: QualityOpsQuery = {}) =>
  unwrapData<QualityOpsOverview>(await service.get('/api/v1/quality/ops/overview', { params }))

export const getEolQuality = async (params: QualityOpsQuery = {}) =>
  unwrapData<EolQuality>(await service.get('/api/v1/quality/ops/eol', { params }))

export const getScrewQuality = async (params: QualityOpsQuery = {}) =>
  unwrapData<ScrewQuality>(await service.get('/api/v1/quality/ops/screw', { params }))

export const getWeldingQuality = async (params: QualityOpsQuery = {}) =>
  unwrapData<WeldingQuality>(await service.get('/api/v1/quality/ops/welding', { params }))

export const getGlueWindow = async (params: QualityOpsQuery = {}) =>
  unwrapData<GlueWindow>(await service.get('/api/v1/quality/ops/glue', { params }))
