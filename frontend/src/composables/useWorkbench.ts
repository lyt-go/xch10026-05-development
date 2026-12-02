import { computed, onMounted, ref, watch, type Ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
  fetchCrossSummary,
  fetchCrossChain,
  supplementInSituTest,
  fetchCredentialReview,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

// 原位测试补登表单字段（按实测日期核定探头标定凭据）
const SUPPLEMENT_FIELDS = [
  '测试编号', '测试钻孔', '测试类型', '测试深度', '测试结果',
  '操作人', '测试日期', '补登日期', '探头编号',
]

// 承载力提交结果时随请求写入的计算结果字段
const RESULT_PARAM_FIELDS = [
  '持力层深度', '承载力特征值', '变形模量', '分析依据', '分析人', '分析日期',
]

export function useWorkbench(moduleKey: Ref<string>) {
  const meta = moduleMeta(moduleKey.value)
  const rows = ref<EntryRow[]>([])
  const total = ref(0)
  const errorMessage = ref('')
  const filters = ref<Record<string, string>>({})
  const filterFields = meta.fields.slice(0, 3)
  const showCreate = ref(false)
  const creating = ref(false)
  const createValues = ref<Record<string, string>>({})

  // 补登（原位测试专属）
  const supplementFields = SUPPLEMENT_FIELDS
  const showSupplement = ref(false)
  const supplementing = ref(false)
  const supplementValues = ref<Record<string, string>>({})
  const supplementMessage = ref('')

  // 提交结果参数（承载力分析专属）
  const resultParamFields = RESULT_PARAM_FIELDS
  const showResultParams = ref(false)
  const resultParams = ref<Record<string, string>>({})
  const resultTarget = ref<EntryRow | null>(null)

  // 原位测试详情里的证书复核进度
  const credentialReview = ref<any>(null)

  const showCrossFeatures = computed(() =>
    ['borehole_record', 'stratum_layer', 'soil_sample', 'lab_test',
     'in_situ_test', 'bearing_capacity', 'survey_report', 'project_register',
     'profile_section', 'parameter_stat', 'quality_check', 'data_archive']
     .includes(meta.key),
  )

  const crossSummary = ref<any>(null)
  const selectedRow = ref<EntryRow | null>(null)
  const rowCrossChain = ref<any>(null)

  const stats = computed(() => [
    { label: meta.metrics[0], value: total.value },
    { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
    {
      label: meta.metrics[2],
      value: rows.value.filter(
        (row) => row.status === (meta.statuses.includes('已确认')
          ? '已确认' : meta.statuses[meta.statuses.length - 1])
      ).length,
    },
  ])

  const statusSummary = computed(() =>
    meta.statuses.map((status) => ({
      status,
      count: rows.value.filter((row) => String(row.status) === status).length,
    })),
  )

  const boreholeProgress = computed(() => {
    if (meta.key !== 'borehole_record') return []
    return rows.value.map((row) => {
      const statusIdx = meta.statuses.indexOf(String(row.status))
      const pct = Math.max(statusIdx * 33, 10)
      const colors = ['#9ca3af', '#3b82f6', '#22c55e', '#8b5cf6']
      return {
        id: String(row['钻孔编号'] || ''),
        status: String(row.status || ''),
        depth: String(row['钻孔深度'] || ''),
        pct: Math.min(pct, 100),
        color: colors[statusIdx] || '#9ca3af',
      }
    })
  })

  const stratumVisualData = computed(() => {
    if (meta.key !== 'stratum_layer') return []
    const soilColors: Record<string, string> = {
      '填土': '#d4a574', '粉质粘土': '#c9a96e', '粘土': '#b8860b',
      '砂土': '#f4a460', '卵石': '#808080', '基岩': '#2f4f4f',
      '粉土': '#deb887', '淤泥': '#2e4057', '圆砾': '#a0a0a0',
    }
    return rows.value.map((row) => {
      const depth = parseFloat(String(row['层底深度'] || '0').replace('m', '')) || 10
      const soil = String(row['岩土名称'] || '')
      const color = soilColors[soil] || '#c9a96e'
      return { name: soil, depth: String(row['层底深度'] || ''), height: Math.max(depth * 6, 40), color }
    })
  })

  const testLinkageData = computed(() => {
    if (meta.key !== 'lab_test') return []
    return rows.value.map((row) => ({
      id: String(row['试验编号'] || ''),
      sampleId: String(row['样品编号'] || ''),
      project: String(row['试验项目'] || ''),
      result: String(row['试验结果'] || ''),
      status: String(row.status || ''),
      statusClass:
        String(row.status) === '已报告'
          ? 'done'
          : String(row.status) === '试验中'
            ? 'in-progress'
            : 'pending',
    }))
  })

  function statusBadge(status: string): string {
    const map: Record<string, string> = {
      '待立项': 'badge-pending', '已立项': 'badge-active', '勘察中': 'badge-progress', '已结题': 'badge-done',
      '待开孔': 'badge-pending', '钻进中': 'badge-progress', '已终孔': 'badge-active', '已封孔': 'badge-done',
      '已报告': 'badge-done', '已通过': 'badge-done', '已发布': 'badge-done',
      '已归档': 'badge-done', '已备份': 'badge-done',
      '待分析': 'badge-pending', '分析中': 'badge-progress', '已挂起': 'badge-pending',
      '已提交': 'badge-active', '已复核': 'badge-done',
      '有效': 'badge-progress', '复核中': 'badge-pending', '已失效': 'badge-done',
      '已签发': 'badge-done',
    }
    return map[status] || ''
  }

  function resetFilters() {
    filters.value = {}
    void reload()
  }

  async function exportRows() {
    errorMessage.value = ''
    try {
      await downloadEntries(meta.key, filters.value)
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '导出失败'
    }
  }

  function openCreate() {
    createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
    errorMessage.value = ''
    showCreate.value = true
  }

  async function submitCreate() {
    creating.value = true
    errorMessage.value = ''
    try {
      const result = await createEntry(meta.key, createValues.value)
      if (!result.ok) throw new Error(result.message)
      showCreate.value = false
      await reload()
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '登记失败'
    } finally {
      creating.value = false
    }
  }

  async function runAction(action: string, row: EntryRow) {
    errorMessage.value = ''
    if (meta.key === 'bearing_capacity' && action === '提交结果') {
      // 结果接口需要随请求提交计算结果
      resultTarget.value = row
      resultParams.value = Object.fromEntries(
        RESULT_PARAM_FIELDS.map((field) => [field, String(row[field] ?? '')]),
      )
      showResultParams.value = true
      return
    }
    try {
      const result = await applyAction(meta.key, Number(row.id), action)
      if (!result.ok) throw new Error(result.message)
      await reload()
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '操作失败'
    }
  }

  async function submitResultParams() {
    const row = resultTarget.value
    if (!row) return
    errorMessage.value = ''
    try {
      const result = await applyAction(meta.key, Number(row.id), '提交结果', resultParams.value)
      if (!result.ok) throw new Error(result.message)
      showResultParams.value = false
      resultTarget.value = null
      await reload()
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '提交结果失败'
      showResultParams.value = false
      resultTarget.value = null
    }
  }

  function openSupplement() {
    supplementValues.value = Object.fromEntries(SUPPLEMENT_FIELDS.map((field) => [field, '']))
    supplementMessage.value = ''
    errorMessage.value = ''
    showSupplement.value = true
  }

  async function submitSupplement() {
    supplementing.value = true
    supplementMessage.value = ''
    errorMessage.value = ''
    try {
      const result = await supplementInSituTest(supplementValues.value)
      if (!result.ok) throw new Error(result.message)
      supplementMessage.value = result.message
      await reload()
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '补登失败'
    } finally {
      supplementing.value = false
    }
  }

  async function loadCrossSummary() {
    errorMessage.value = ''
    try {
      crossSummary.value = await fetchCrossSummary(meta.key)
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '链路摘要加载失败'
    }
  }

  async function rowClick(row: EntryRow) {
    selectedRow.value = row
    errorMessage.value = ''
    credentialReview.value = null
    try {
      rowCrossChain.value = await fetchCrossChain(meta.key, Number(row.id))
    } catch {
      rowCrossChain.value = null
    }
    if (meta.key === 'in_situ_test' && row['测试编号']) {
      // 原位测试详情：按原测试编号找回证书关联与复核进度
      try {
        credentialReview.value = await fetchCredentialReview(String(row['测试编号']))
      } catch {
        credentialReview.value = null
      }
    }
  }

  let requestNumber = 0
  async function reload() {
    const current = ++requestNumber
    errorMessage.value = ''
    try {
      const payload = await listEntries(meta.key, filters.value)
      if (current !== requestNumber) return
      rows.value = payload.items
      total.value = payload.total
    } catch (error) {
      if (current === requestNumber)
        errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
    }
  }

  onMounted(() => {
    void reload()
    void loadCrossSummary()
  })
  watch(moduleKey, () => {
    void reload()
    void loadCrossSummary()
  })

  return {
    meta,
    rows,
    total,
    errorMessage,
    filters,
    filterFields,
    showCreate,
    creating,
    createValues,
    showCrossFeatures,
    crossSummary,
    selectedRow,
    rowCrossChain,
    stats,
    statusSummary,
    boreholeProgress,
    stratumVisualData,
    testLinkageData,
    statusBadge,
    supplementFields,
    showSupplement,
    supplementing,
    supplementValues,
    supplementMessage,
    resultParamFields,
    showResultParams,
    resultParams,
    credentialReview,
    resetFilters,
    exportRows,
    openCreate,
    submitCreate,
    runAction,
    submitResultParams,
    openSupplement,
    submitSupplement,
    loadCrossSummary,
    rowClick,
    reload,
  }
}