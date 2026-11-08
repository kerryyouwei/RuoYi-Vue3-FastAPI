<template>
  <div class="app-container">
    <!-- 操作栏 -->
    <el-card shadow="never" class="mb8">
      <template #header>
        <div class="card-header">
          <span>通用策略选股</span>
          <el-tag type="info" effect="plain">数据来源：Baostock（K线共享缓存）</el-tag>
        </div>
      </template>

      <div class="action-bar">
        <el-select
          v-model="currentFormulaCode"
          placeholder="选择策略公式"
          style="width: 260px"
          :disabled="calculating"
          @change="handleFormulaChange"
        >
          <el-option
            v-for="item in enabledFormulas"
            :key="item.formulaCode"
            :label="`${item.formulaName}（${item.conditionCount}个条件）`"
            :value="item.formulaCode"
          />
        </el-select>
        <el-button
          type="primary"
          icon="DataAnalysis"
          :loading="calculating"
          :disabled="!currentFormulaCode"
          @click="handleCalculate"
        >
          {{ calculating ? '计算中...' : '开始计算' }}
        </el-button>
        <el-button v-if="calculating" type="danger" plain icon="SwitchButton" @click="handleCancelCalc">
          取消计算
        </el-button>
        <el-button icon="Plus" :disabled="!hasResults || calculating" @click="handleAddToPool">
          {{ selectedCodes.length ? `加入股票池（已选${selectedCodes.length}）` : '加入股票池' }}
        </el-button>
        <el-button icon="Refresh" :disabled="calculating" @click="refreshAll">刷新</el-button>
      </div>
      <div v-if="currentFormula" class="formula-desc">{{ currentFormula.description }}</div>
    </el-card>

    <!-- 条件参数（运行时覆盖） -->
    <el-card v-if="currentFormulaDetail" shadow="never" class="mb8">
      <template #header>
        <div class="card-header">
          <span>条件参数（修改后仅本次计算生效，不回写公式）</span>
          <el-button
            size="small"
            :disabled="calculating || !paramOverridesDirty"
            @click="resetOverrides"
          >
            恢复默认
          </el-button>
        </div>
      </template>
      <div class="condition-list">
        <div v-for="block in currentFormulaDetail.conditionSpec" :key="block.id" class="condition-item">
          <div class="condition-item-title">
            <span class="condition-name">{{ conditionLabel(block.type) }}</span>
            <span class="condition-id">{{ block.id }}</span>
          </div>
          <div class="condition-item-params">
            <div v-for="param in conditionParamsMeta(block.type)" :key="param.key" class="condition-param">
              <span class="param-label">{{ param.label }}</span>
              <template v-if="param.type === 'boolean'">
                <el-switch v-model="getOverride(block, param).value" />
              </template>
              <template v-else-if="param.type === 'periods'">
                <el-input v-model="getOverride(block, param).text" style="width: 170px" />
              </template>
              <template v-else-if="param.type === 'blocks'">
                <span class="text-muted">{{ formatBlocksRefs(block.params[param.key]) }}</span>
              </template>
              <template v-else>
                <el-input-number
                  v-model="getOverride(block, param).value"
                  :min="param.min ?? undefined"
                  :max="param.max ?? undefined"
                  :step="param.step ?? (param.type === 'int' ? 1 : 0.1)"
                  :precision="param.type === 'int' ? 0 : undefined"
                  :controls="false"
                  style="width: 130px"
                />
              </template>
            </div>
            <span v-if="!conditionParamsMeta(block.type).length" class="text-muted">该条件无需参数</span>
          </div>
        </div>
      </div>
    </el-card>

    <!-- 批次信息 -->
    <el-card v-if="batchInfo" shadow="never" class="mb8">
      <div class="batch-info">
        <span>最新计算：{{ batchInfo.calcDate }}</span>
        <el-divider direction="vertical" />
        <span>状态：<el-tag :type="batchStatusType" size="small">{{ batchStatusText }}</el-tag></span>
        <el-divider direction="vertical" />
        <span>参与计算：<b>{{ batchInfo.totalCount }}</b> 只</span>
        <el-divider direction="vertical" />
        <span>入选：<b class="text-success">{{ batchInfo.selectedCount }}</b> 只</span>
        <template v-if="batchInfo.elapsedSeconds != null">
          <el-divider direction="vertical" />
          <span>耗时：<b>{{ batchInfo.elapsedSeconds }}s</b></span>
        </template>
      </div>
      <el-alert
        v-if="batchInfo.status === 'running'"
        :title="batchInfo.message || '后台计算进行中...'"
        type="info"
        :closable="false"
        show-icon
        class="mt8"
      />
      <el-alert
        v-else-if="batchInfo.status === 'failed'"
        :title="`计算失败：${batchInfo.message || '未知错误'}`"
        type="error"
        :closable="false"
        show-icon
        class="mt8"
      />
      <el-alert
        v-else-if="batchInfo.status === 'completed' && !batchInfo.selectedCount"
        title="本批次没有入选股票，已自动切换为「全部结果」，可展开行查看未通过原因"
        type="warning"
        :closable="false"
        show-icon
        class="mt8"
      />
    </el-card>

    <!-- 结果表格 -->
    <el-card shadow="never">
      <template #header>
        <div class="card-header">
          <span>选股结果</span>
          <div class="result-controls">
            <el-radio-group v-model="selectedOnly" size="small" @change="loadResults">
              <el-radio-button :value="true">仅入选</el-radio-button>
              <el-radio-button :value="false">全部结果</el-radio-button>
            </el-radio-group>
            <el-input
              v-model="keyword"
              placeholder="搜索代码/名称"
              clearable
              size="small"
              style="width: 180px; margin-left: 12px"
              @clear="loadResults"
              @keyup.enter="loadResults"
            >
              <template #prefix><el-icon><Search /></el-icon></template>
            </el-input>
          </div>
        </div>
      </template>

      <el-table
        ref="resultTableRef"
        v-loading="loading"
        :data="resultRows"
        row-key="code"
        border
        stripe
        size="small"
        :empty-text="resultEmptyText"
        @selection-change="handleSelectionChange"
      >
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="diagnosis">
              <div v-for="(passed, condId) in row.conditionResults || {}" :key="condId" class="diagnosis-item">
                <span class="diagnosis-label">{{ conditionIdLabel(condId) }}（{{ condId }}）：</span>
                <el-tag :type="passed ? 'success' : 'danger'" size="small">{{ passed ? '✓ 通过' : '✗ 未通过' }}</el-tag>
                <span class="diagnosis-metrics">{{ formatMetrics(row.metrics?.[condId]) }}</span>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column type="selection" width="45" fixed="left" :selectable="isRowSelectable" />
        <el-table-column prop="code" label="代码" width="80" fixed="left" />
        <el-table-column prop="name" label="名称" width="110" fixed="left" />
        <el-table-column prop="failReason" label="未通过条件" min-width="180" show-overflow-tooltip />
        <el-table-column prop="calcDate" label="计算日期" width="110" />
        <el-table-column prop="selected" label="入选" width="80" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.selected" type="success" size="small">入选</el-tag>
            <el-tag v-else type="info" size="small">未入选</el-tag>
          </template>
        </el-table-column>
      </el-table>

      <pagination
        v-show="total > 0"
        v-model:page="pageNum"
        v-model:limit="pageSize"
        :total="total"
        @pagination="loadResults"
      />
    </el-card>

    <!-- 加入股票池对话框 -->
    <el-dialog v-model="poolDialogVisible" title="加入股票池" width="400px">
      <el-form label-width="80px">
        <el-form-item label="股票池名称">
          <el-select v-model="poolName" filterable allow-create placeholder="选择或输入股票池名称" style="width: 100%">
            <el-option v-for="name in poolNames" :key="name.poolName" :label="`${name.poolName} (${name.stockCount})`" :value="name.poolName" />
          </el-select>
        </el-form-item>
        <el-form-item label="加入范围">
          <span class="text-muted">
            <template v-if="selectedCodes.length">
              将把已勾选的 {{ selectedCodes.length }} 只入选股票加入「{{ poolName }}」
            </template>
            <template v-else>
              将把当前批次全部 {{ batchInfo?.selectedCount || 0 }} 只入选股票加入「{{ poolName }}」
            </template>
          </span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="poolDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="poolAdding" @click="confirmAddToPool">确定</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup name="StrategyScreen">
import { ref, computed, onMounted, onUnmounted, getCurrentInstance } from 'vue'
import { ElMessage } from 'element-plus'
import {
  calculateStrategyScreen,
  cancelStrategyScreenCalculation,
  listEnabledFormulas,
  listScreenConditionTypes,
  listScreenResults,
  getLatestScreenBatch,
  addScreenToPool,
  listStockPoolNames
} from '@/api/system/strategyScreen'
import { getStrategyFormula } from '@/api/system/strategyFormula'

const { proxy } = getCurrentInstance()

const calculating = ref(false)
const loading = ref(false)
const enabledFormulas = ref([])
const currentFormulaCode = ref('')
const currentFormulaDetail = ref(null)
const conditionTypes = ref([])
const overrides = ref({})

const batchInfo = ref(null)
const hasResults = ref(false)
const resultRows = ref([])
const total = ref(0)
const pageNum = ref(1)
const pageSize = ref(20)
const selectedOnly = ref(true)
const keyword = ref('')
const resultTableRef = ref()
const selectedRows = ref([])

const poolDialogVisible = ref(false)
const poolName = ref('default')
const poolNames = ref([])
const poolAdding = ref(false)
let calcTimer = null
let calcPollCount = 0

const currentFormula = computed(() =>
  enabledFormulas.value.find(item => item.formulaCode === currentFormulaCode.value)
)

const conditionMetaMap = computed(() => {
  const map = {}
  conditionTypes.value.forEach(meta => {
    map[meta.type] = meta
  })
  return map
})

const conditionIdMap = computed(() => {
  const map = {}
  ;(currentFormulaDetail.value?.conditionSpec || []).forEach(block => {
    map[block.id] = conditionMetaMap.value[block.type]?.label || block.type
  })
  return map
})

const batchStatusText = computed(() => ({
  running: '计算中',
  completed: '完成',
  failed: '失败'
}[batchInfo.value?.status] || batchInfo.value?.status))

const batchStatusType = computed(() => ({
  running: 'warning',
  completed: 'success',
  failed: 'danger'
}[batchInfo.value?.status] || 'info'))

// 参数覆盖是否有改动
const paramOverridesDirty = computed(() => {
  return buildParamOverrides() !== null
})

function conditionLabel(type) {
  return conditionMetaMap.value[type]?.label || type
}

function conditionIdLabel(condId) {
  return conditionIdMap.value[condId] || condId
}

function formatBlocksRefs(refs) {
  const list = refs || []
  return list.length ? list.map(conditionIdLabel).join('、') : '未引用条件块'
}

function conditionParamsMeta(type) {
  return conditionMetaMap.value[type]?.params || []
}

function blockDefaults(block) {
  const defaults = {}
  conditionParamsMeta(block.type).forEach(param => {
    defaults[param.key] = param.type === 'boolean' ? !!param.default : param.default
  })
  return defaults
}

// 每个条件块参数的覆盖编辑状态（value=数值/布尔，text=周期列表文本）
function getOverride(block, param) {
  const container = overrides.value[block.id] || {}
  const state = container[param.key]
  if (state !== undefined) return state
  const defaultValue = blockDefaults(block)[param.key]
  const newState = param.type === 'periods'
    ? { text: (defaultValue || []).join(','), default: JSON.stringify(defaultValue || []) }
    : { value: defaultValue, default: defaultValue }
  if (!overrides.value[block.id]) overrides.value[block.id] = {}
  overrides.value[block.id][param.key] = newState
  return newState
}

function parseOverrideParams(block) {
  const defaults = blockDefaults(block)
  const params = {}
  let dirty = false
  const container = overrides.value[block.id] || {}
  conditionParamsMeta(block.type).forEach(param => {
    if (param.type === 'blocks') {
      // OR组合引用为公式结构参数，不支持运行时覆盖，避免引用比较误判为已修改
      return
    }
    const state = container[param.key]
    if (param.type === 'periods') {
      const text = state?.text ?? (defaults[param.key] || []).join(',')
      const parsed = text.split(/[,，]/).map(item => Number(item.trim())).filter(item => Number.isFinite(item) && item > 0)
      if (JSON.stringify(parsed) !== JSON.stringify(defaults[param.key] || [])) {
        params[param.key] = parsed
        dirty = true
      }
    } else {
      const value = state?.value
      if (value !== undefined && value !== defaults[param.key]) {
        params[param.key] = value
        dirty = true
      }
    }
  })
  return { params, dirty }
}

function buildParamOverrides() {
  if (!currentFormulaDetail.value) return null
  const result = {}
  let dirty = false
  ;(currentFormulaDetail.value.conditionSpec || []).forEach(block => {
    const { params, dirty: blockDirty } = parseOverrideParams(block)
    if (blockDirty) {
      result[block.id] = params
      dirty = true
    }
  })
  return dirty ? result : null
}

function resetOverrides() {
  overrides.value = {}
  ElMessage.success('已恢复默认参数')
}

async function loadEnabledFormulas() {
  try {
    const res = await listEnabledFormulas()
    enabledFormulas.value = res.data || []
    if (!currentFormulaCode.value && enabledFormulas.value.length) {
      currentFormulaCode.value = enabledFormulas.value[0].formulaCode
      await handleFormulaChange()
    }
  } catch (e) {
    console.warn('获取策略列表失败', e)
  }
}

async function loadConditionTypes() {
  try {
    const res = await listScreenConditionTypes()
    conditionTypes.value = res.data || []
  } catch (e) {
    console.warn('获取条件类型失败', e)
  }
}

async function handleFormulaChange() {
  batchInfo.value = null
  hasResults.value = false
  resultRows.value = []
  total.value = 0
  overrides.value = {}
  currentFormulaDetail.value = null
  if (!currentFormulaCode.value) return
  try {
    const res = await getStrategyFormula(currentFormulaCode.value)
    currentFormulaDetail.value = res.data
  } catch (e) {
    console.warn('获取公式详情失败', e)
    return
  }
  await loadLatestBatch()
}

async function loadLatestBatch() {
  if (!currentFormulaCode.value) return
  try {
    const res = await getLatestScreenBatch(currentFormulaCode.value)
    if (res.data) {
      batchInfo.value = res.data
      hasResults.value = true
      if (res.data.status === 'running') {
        // 仅继续观察已在后台运行的任务，页面进入不会触发新计算
        calculating.value = true
        startCalcPolling(res.data.batchId)
      } else {
        calculating.value = false
        if (res.data.status === 'completed' && !res.data.selectedCount) {
          selectedOnly.value = false
        }
        loadResults()
      }
    } else {
      batchInfo.value = null
      hasResults.value = false
      resultRows.value = []
      total.value = 0
    }
  } catch (e) {
    console.warn('获取最新批次失败', e)
  }
}

async function loadResults() {
  if (!currentFormulaCode.value) return
  selectedRows.value = []
  loading.value = true
  try {
    const res = await listScreenResults({
      formulaCode: currentFormulaCode.value,
      selectedOnly: selectedOnly.value,
      keyword: keyword.value || undefined,
      pageNum: pageNum.value,
      pageSize: pageSize.value
    })
    resultRows.value = res.rows || []
    total.value = res.total || 0
  } catch (e) {
    console.warn('加载结果失败', e)
  } finally {
    loading.value = false
  }
}

async function refreshAll() {
  await loadLatestBatch()
}

async function handleCalculate() {
  if (!currentFormulaCode.value) return
  calculating.value = true
  const previousBatchId = batchInfo.value?.batchId
  try {
    const payload = { formulaCode: currentFormulaCode.value }
    const overridesPayload = buildParamOverrides()
    if (overridesPayload) {
      payload.paramOverrides = overridesPayload
    }
    const res = await calculateStrategyScreen(payload)
    ElMessage.info(res.msg || '已开始后台计算，请稍后刷新结果')
    startCalcPolling(previousBatchId)
  } catch (e) {
    calculating.value = false
    ElMessage.error(e.msg || '启动计算失败，请稍后重试')
  }
}

async function handleCancelCalc() {
  try {
    const res = await cancelStrategyScreenCalculation()
    ElMessage.info(res.msg || '已请求取消计算')
  } catch (e) {
    ElMessage.error(e.msg || '取消失败，请稍后重试')
  }
}

function startCalcPolling(previousBatchId) {
  if (calcTimer) {
    clearTimeout(calcTimer)
    calcTimer = null
  }
  calcPollCount = 0

  const poll = async () => {
    calcPollCount += 1
    try {
      const res = await getLatestScreenBatch(currentFormulaCode.value)
      const next = res.data
      if (next) {
        // running期间也更新，用于展示后端逐步进度
        batchInfo.value = next
      }
      const changed = next && (next.batchId !== previousBatchId || next.status === 'failed')
      if (changed && next.status !== 'running') {
        calculating.value = false
        if (next.status === 'failed') {
          ElMessage.error(`计算失败：${next.message || '未知错误'}`)
        } else {
          hasResults.value = true
          pageNum.value = 1
          if (!next.selectedCount) {
            selectedOnly.value = false
          }
          loadResults()
          ElMessage.success(`计算完成！共${next.totalCount}只，入选${next.selectedCount}只`)
        }
        return
      }
    } catch (e) {
      console.warn('查询计算进度失败', e)
    }

    if (calcPollCount >= 600) {
      calculating.value = false
      ElMessage.warning('后台计算时间较长，可稍后点击"刷新"查看结果')
      return
    }
    calcTimer = setTimeout(poll, 3000)
  }

  poll()
}

onUnmounted(() => {
  if (calcTimer) {
    clearTimeout(calcTimer)
    calcTimer = null
  }
})

function formatMetrics(metrics) {
  if (!metrics) return ''
  return Object.entries(metrics)
    .map(([key, value]) => `${key}=${typeof value === 'number' ? value : JSON.stringify(value)}`)
    .join('  ')
}

function isRowSelectable(row) {
  return row.selected === 1
}

function handleSelectionChange(selection) {
  selectedRows.value = selection
}

const selectedCodes = computed(() => selectedRows.value.map(row => row.code))
const resultEmptyText = computed(() => {
  if (!batchInfo.value) return '请选择策略公式后点击「开始计算」'
  if (batchInfo.value.status === 'running') return '后台计算进行中...'
  if (batchInfo.value.status === 'failed') return '计算失败，请查看上方错误信息'
  return selectedOnly.value ? '本批次暂无入选股票，可切换「全部结果」查看明细' : '本批次暂无计算结果'
})

async function handleAddToPool() {
  const targetCount = selectedCodes.value.length || batchInfo.value?.selectedCount || 0
  if (!targetCount) {
    ElMessage.warning('当前批次没有可加入股票池的入选股票')
    return
  }

  poolDialogVisible.value = true
  try {
    const res = await listStockPoolNames()
    poolNames.value = res.data || []
  } catch (e) {
    console.warn('获取股票池列表失败', e)
  }
}

async function confirmAddToPool() {
  if (!poolName.value) {
    ElMessage.warning('请选择或输入股票池名称')
    return
  }
  poolAdding.value = true
  try {
    const payload = { poolName: poolName.value, formulaCode: currentFormulaCode.value }
    if (selectedCodes.value.length > 0) {
      payload.codes = selectedCodes.value
    }
    const res = await addScreenToPool(payload)
    ElMessage.success(`已加入股票池「${poolName.value}」：新增${res.data.addedCount}只，跳过${res.data.skippedCount}只`)
    poolDialogVisible.value = false
    resultTableRef.value?.clearSelection()
    selectedRows.value = []
  } catch (e) {
    ElMessage.error(e.msg || '加入股票池失败')
  } finally {
    poolAdding.value = false
  }
}

onMounted(() => {
  loadConditionTypes()
  loadEnabledFormulas()
})
</script>

<style scoped>
.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.action-bar {
  display: flex;
  gap: 12px;
  align-items: center;
}
.formula-desc {
  margin-top: 8px;
  font-size: 13px;
  color: var(--el-text-color-secondary);
}
.condition-list {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 12px;
}
.condition-item {
  padding: 10px 12px;
  border: 1px solid var(--el-border-color-light);
  border-radius: 6px;
}
.condition-item-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.condition-name {
  font-weight: 600;
}
.condition-id {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.condition-item-params {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
.condition-param {
  display: flex;
  align-items: center;
  gap: 6px;
}
.param-label {
  font-size: 13px;
  color: var(--el-text-color-secondary);
}
.batch-info {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.result-controls {
  display: flex;
  align-items: center;
}
.diagnosis {
  padding: 8px 16px;
}
.diagnosis-item {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}
.diagnosis-label {
  min-width: 160px;
}
.diagnosis-metrics {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.text-muted {
  color: var(--el-text-color-secondary);
}
.text-success {
  color: var(--el-color-success);
  font-weight: bold;
}
.mt8 {
  margin-top: 8px;
}
</style>
