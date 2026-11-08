<template>
  <div class="app-container">
    <!-- 查询区 -->
    <el-form :inline="true" label-width="70px">
      <el-form-item label="关键词">
        <el-input v-model="queryParams.keyword" placeholder="编码/名称" clearable style="width: 180px" @keyup.enter="getList" />
      </el-form-item>
      <el-form-item label="分类">
        <el-input v-model="queryParams.category" placeholder="如：均线趋势" clearable style="width: 160px" />
      </el-form-item>
      <el-form-item label="状态">
        <el-select v-model="queryParams.status" placeholder="全部" clearable style="width: 110px">
          <el-option label="启用" :value="1" />
          <el-option label="停用" :value="0" />
        </el-select>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" icon="Search" @click="handleQuery">搜索</el-button>
        <el-button icon="Refresh" @click="resetQuery">重置</el-button>
      </el-form-item>
    </el-form>

    <el-row :gutter="10" class="mb8">
      <el-col :span="1.5">
        <el-button type="primary" plain icon="Plus" @click="handleAdd">新增策略</el-button>
      </el-col>
      <right-toolbar v-model:showSearch="showSearch" @queryTable="getList"></right-toolbar>
    </el-row>

    <!-- 表格 -->
    <el-table v-loading="loading" :data="formulaRows" stripe>
      <el-table-column label="编码" prop="formulaCode" width="140" />
      <el-table-column label="名称" prop="formulaName" width="160" show-overflow-tooltip />
      <el-table-column label="分类" prop="category" width="110" />
      <el-table-column label="描述" prop="description" min-width="200" show-overflow-tooltip />
      <el-table-column label="条件数" width="80" align="center">
        <template #default="{ row }">{{ (row.conditionSpec || []).length }}</template>
      </el-table-column>
      <el-table-column label="状态" width="90" align="center">
        <template #default="{ row }">
          <el-switch
            v-model="row.status"
            :active-value="1"
            :inactive-value="0"
            @change="handleStatusChange(row)"
          />
        </template>
      </el-table-column>
      <el-table-column label="更新时间" prop="updateTime" width="170" />
      <el-table-column label="操作" width="160" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" icon="View" @click="handleView(row)">公式</el-button>
          <el-button link type="primary" icon="Edit" @click="handleEdit(row)">编辑</el-button>
          <el-button link type="danger" icon="Delete" @click="handleDelete(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <pagination
      v-show="total > 0"
      v-model:page="queryParams.pageNum"
      v-model:limit="queryParams.pageSize"
      :total="total"
      @pagination="getList"
    />

    <!-- 新增/编辑对话框 -->
    <el-dialog v-model="dialogVisible" :title="form.id ? '编辑策略公式' : '新增策略公式'" width="860px" top="5vh">
      <el-form ref="formRef" :model="form" :rules="rules" label-width="100px">
        <el-row :gutter="12">
          <el-col :span="10">
            <el-form-item label="公式编码" prop="formulaCode">
              <el-input v-model="form.formulaCode" :disabled="!!form.id" placeholder="如 ma_spread" />
            </el-form-item>
          </el-col>
          <el-col :span="10">
            <el-form-item label="策略名称" prop="formulaName">
              <el-input v-model="form.formulaName" placeholder="如 均线发散选股" />
            </el-form-item>
          </el-col>
          <el-col :span="4">
            <el-form-item label="状态" label-width="50px">
              <el-switch v-model="form.status" :active-value="1" :inactive-value="0" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="12">
          <el-col :span="10">
            <el-form-item label="分类">
              <el-input v-model="form.category" placeholder="如 均线趋势" />
            </el-form-item>
          </el-col>
          <el-col :span="14">
            <el-form-item label="描述">
              <el-input v-model="form.description" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="原始公式">
          <el-input v-model="form.formulaText" type="textarea" :rows="4" placeholder="原始通达信等公式文本，仅作参考文档" />
        </el-form-item>

        <el-form-item label="排除名称">
          <el-input v-model="excludeKeywordsText" placeholder="名称包含关键词即排除，英文逗号分隔，如 ST,*" />
        </el-form-item>
        <el-form-item label="排除前缀">
          <el-input v-model="excludePrefixesText" placeholder="代码前缀即排除，英文逗号分隔，如 688,8,9,4" />
        </el-form-item>

        <el-form-item label="条件块">
          <div class="condition-editor">
            <div v-for="(block, index) in form.conditionSpec" :key="index" class="condition-block">
              <div class="condition-block-header">
                <span class="condition-index">{{ index + 1 }}.</span>
                <el-select
                  v-model="block.type"
                  placeholder="选择条件类型"
                  style="width: 200px"
                  @change="handleTypeChange(block)"
                >
                  <el-option
                    v-for="meta in conditionTypes"
                    :key="meta.type"
                    :label="meta.label"
                    :value="meta.type"
                  />
                </el-select>
                <div class="condition-actions">
                  <el-button link icon="Top" :disabled="index === 0" @click="moveCondition(index, -1)" />
                  <el-button link icon="Bottom" :disabled="index === form.conditionSpec.length - 1" @click="moveCondition(index, 1)" />
                  <el-button link type="danger" icon="Delete" @click="removeCondition(index)" />
                </div>
              </div>
              <div v-if="blockParamsMeta(block.type).length" class="condition-params">
                <div v-for="param in blockParamsMeta(block.type)" :key="param.key" class="condition-param">
                  <span class="param-label">{{ param.label }}</span>
                  <template v-if="param.type === 'boolean'">
                    <el-switch v-model="block.params[param.key]" />
                  </template>
                  <template v-else-if="param.type === 'periods'">
                    <el-input
                      v-model="block.params[param.key + '_text']"
                      :placeholder="'如 ' + (param.default || []).join(',')"
                      style="width: 180px"
                    />
                  </template>
                  <template v-else-if="param.type === 'blocks'">
                    <el-select
                      v-model="block.params[param.key]"
                      multiple
                      placeholder="选择之前定义的条件块"
                      style="width: 260px"
                    >
                      <el-option
                        v-for="(item, bIndex) in form.conditionSpec.slice(0, index)"
                        :key="bIndex"
                        :label="`${bIndex + 1}. ${conditionLabel(item.type)}`"
                        :value="`c${bIndex + 1}`"
                      />
                    </el-select>
                  </template>
                  <template v-else>
                    <el-input-number
                      v-model="block.params[param.key]"
                      :min="param.min ?? undefined"
                      :max="param.max ?? undefined"
                      :step="param.step ?? (param.type === 'int' ? 1 : 0.1)"
                      :precision="param.type === 'int' ? 0 : undefined"
                      :controls="false"
                      style="width: 140px"
                    />
                  </template>
                </div>
              </div>
            </div>
            <el-button type="primary" plain icon="Plus" size="small" @click="addCondition">添加条件</el-button>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="handleSave">保存</el-button>
      </template>
    </el-dialog>

    <!-- 原始公式查看对话框 -->
    <el-dialog v-model="formulaTextVisible" :title="`原始公式 - ${viewingName}`" width="640px">
      <pre class="formula-text">{{ viewingText || '（未填写）' }}</pre>
      <template #footer>
        <el-button @click="formulaTextVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup name="StrategyFormula">
import { ref, reactive, onMounted, computed, getCurrentInstance } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  listStrategyFormula,
  getStrategyFormula,
  addStrategyFormula,
  updateStrategyFormula,
  changeFormulaStatus,
  delStrategyFormula,
  listConditionTypes
} from '@/api/system/strategyFormula'

const { proxy } = getCurrentInstance()

const loading = ref(false)
const showSearch = ref(true)
const formulaRows = ref([])
const total = ref(0)
const conditionTypes = ref([])

const queryParams = reactive({
  keyword: '',
  category: '',
  status: undefined,
  pageNum: 1,
  pageSize: 10
})

const dialogVisible = ref(false)
const saving = ref(false)
const formRef = ref()

const emptyForm = () => ({
  id: undefined,
  formulaCode: '',
  formulaName: '',
  category: '',
  description: '',
  formulaText: '',
  conditionSpec: [],
  status: 1
})
const form = reactive(emptyForm())

const excludeKeywordsText = ref('ST,*')
const excludePrefixesText = ref('688,8,9,4')

const formulaTextVisible = ref(false)
const viewingName = ref('')
const viewingText = ref('')

const rules = {
  formulaCode: [
    { required: true, message: '请输入公式编码', trigger: 'blur' },
    { pattern: /^[a-zA-Z][a-zA-Z0-9_]*$/, message: '编码必须以字母开头，仅含字母/数字/下划线', trigger: 'blur' }
  ],
  formulaName: [{ required: true, message: '请输入策略名称', trigger: 'blur' }]
}

const typeMetaMap = computed(() => {
  const map = {}
  conditionTypes.value.forEach(meta => {
    map[meta.type] = meta
  })
  return map
})

function blockParamsMeta(type) {
  return typeMetaMap.value[type]?.params || []
}

function conditionLabel(type) {
  return typeMetaMap.value[type]?.label || type
}

function parseListText(text) {
  return (text || '')
    .split(/[,，]/)
    .map(item => item.trim())
    .filter(Boolean)
}

function parsePeriodsText(text) {
  const items = parseListText(text).map(item => Number(item))
  return items
}

async function loadConditionTypes() {
  try {
    const res = await listConditionTypes()
    conditionTypes.value = res.data || []
  } catch (e) {
    console.warn('获取条件类型失败', e)
  }
}

async function getList() {
  loading.value = true
  try {
    const res = await listStrategyFormula({
      keyword: queryParams.keyword || undefined,
      category: queryParams.category || undefined,
      status: queryParams.status ?? undefined,
      pageNum: queryParams.pageNum,
      pageSize: queryParams.pageSize
    })
    formulaRows.value = res.rows || []
    total.value = res.total || 0
  } catch (e) {
    console.warn('查询策略公式失败', e)
  } finally {
    loading.value = false
  }
}

function handleQuery() {
  queryParams.pageNum = 1
  getList()
}

function resetQuery() {
  queryParams.keyword = ''
  queryParams.category = ''
  queryParams.status = undefined
  handleQuery()
}

function handleTypeChange(block) {
  const meta = typeMetaMap.value[block.type]
  const params = {}
  if (meta) {
    meta.params.forEach(param => {
      if (param.type === 'periods') {
        params[param.key] = [...(param.default || [])]
        params[param.key + '_text'] = (param.default || []).join(',')
      } else if (param.type === 'boolean') {
        params[param.key] = !!param.default
      } else if (param.type === 'blocks') {
        params[param.key] = Array.isArray(param.default) ? [...param.default] : []
      } else {
        params[param.key] = param.default ?? undefined
      }
    })
  }
  block.params = params
}

function addCondition() {
  form.conditionSpec.push({ type: conditionTypes.value[0]?.type || '', params: {} })
  const block = form.conditionSpec[form.conditionSpec.length - 1]
  if (block.type) handleTypeChange(block)
}

function removeCondition(index) {
  form.conditionSpec.splice(index, 1)
}

function moveCondition(index, direction) {
  const target = index + direction
  if (target < 0 || target >= form.conditionSpec.length) return
  const [item] = form.conditionSpec.splice(index, 1)
  form.conditionSpec.splice(target, 0, item)
}

function buildSavePayload() {
  // 将 periods 文本还原为数组
  const conditionSpec = form.conditionSpec.map(block => {
    const params = { ...block.params }
    Object.keys(params).forEach(key => {
      if (key.endsWith('_text')) {
        const realKey = key.slice(0, -5)
        const parsed = parsePeriodsText(params[key])
        if (parsed.length) params[realKey] = parsed
        delete params[key]
      }
    })
    return { type: block.type, params }
  })
  return {
    id: form.id || undefined,
    formulaCode: form.formulaCode,
    formulaName: form.formulaName,
    category: form.category || undefined,
    description: form.description || undefined,
    formulaText: form.formulaText || undefined,
    conditionSpec,
    riskFilters: {
      excludeNameKeywords: parseListText(excludeKeywordsText.value),
      excludeCodePrefixes: parseListText(excludePrefixesText.value)
    },
    status: form.status
  }
}

function handleAdd() {
  Object.assign(form, emptyForm())
  form.conditionSpec = []
  excludeKeywordsText.value = 'ST,*'
  excludePrefixesText.value = '688,8,9,4'
  dialogVisible.value = true
}

async function handleEdit(row) {
  try {
    const res = await getStrategyFormula(row.formulaCode)
    const detail = res.data
    Object.assign(form, {
      id: detail.id,
      formulaCode: detail.formulaCode,
      formulaName: detail.formulaName,
      category: detail.category || '',
      description: detail.description || '',
      formulaText: detail.formulaText || '',
      status: detail.status,
      conditionSpec: []
    })
    const riskFilters = detail.riskFilters || {}
    excludeKeywordsText.value = (riskFilters.excludeNameKeywords || []).join(',')
    excludePrefixesText.value = (riskFilters.excludeCodePrefixes || []).join(',')
    // 渲染条件块参数（补齐文本框字段）
    form.conditionSpec = (detail.conditionSpec || []).map(block => {
      const newBlock = { type: block.type, params: {} }
      const meta = typeMetaMap.value[block.type]
      const defaults = meta ? meta.params : []
      const merged = {}
      defaults.forEach(param => {
        if (param.type === 'periods') {
          merged[param.key] = [...(param.default || [])]
          merged[param.key + '_text'] = (param.default || []).join(',')
        } else if (param.type === 'boolean') {
          merged[param.key] = !!param.default
        } else {
          merged[param.key] = param.default ?? undefined
        }
      })
      Object.keys(block.params || {}).forEach(key => {
        if (defaults.some(param => param.key === key && param.type === 'periods')) {
          merged[key] = [...(block.params[key] || [])]
          merged[key + '_text'] = (block.params[key] || []).join(',')
        } else {
          merged[key] = block.params[key]
        }
      })
      newBlock.params = merged
      return newBlock
    })
    dialogVisible.value = true
  } catch (e) {
    ElMessage.error(e.msg || '获取公式详情失败')
  }
}

function handleView(row) {
  viewingName.value = row.formulaName
  viewingText.value = row.formulaText || ''
  formulaTextVisible.value = true
}

async function handleSave() {
  try {
    await formRef.value?.validate()
  } catch {
    return
  }
  if (!form.conditionSpec.length) {
    ElMessage.warning('请至少添加一个条件块')
    return
  }
  const invalid = form.conditionSpec.find(block => !block.type)
  if (invalid) {
    ElMessage.warning('存在未选择类型的条件块')
    return
  }
  saving.value = true
  try {
    const payload = buildSavePayload()
    if (form.id) {
      await updateStrategyFormula(payload)
      ElMessage.success('修改成功')
    } else {
      await addStrategyFormula(payload)
      ElMessage.success('新增成功')
    }
    dialogVisible.value = false
    getList()
  } catch (e) {
    ElMessage.error(e.msg || '保存失败')
  } finally {
    saving.value = false
  }
}

async function handleStatusChange(row) {
  const nextStatus = row.status
  const action = nextStatus === 1 ? '启用' : '停用'
  try {
    await ElMessageBox.confirm(`确认要${action}策略「${row.formulaName}」吗？`, '提示', { type: 'warning' })
    await changeFormulaStatus({ formulaCode: row.formulaCode, status: nextStatus })
    ElMessage.success(`${action}成功`)
  } catch (e) {
    row.status = nextStatus === 1 ? 0 : 1
    if (e !== 'cancel' && e?.msg) ElMessage.error(e.msg)
  }
}

async function handleDelete(row) {
  try {
    await ElMessageBox.confirm(`确认删除策略「${row.formulaName}」吗？已产生计算批次的公式无法删除。`, '警告', { type: 'warning' })
    await delStrategyFormula(row.formulaCode)
    ElMessage.success('删除成功')
    getList()
  } catch (e) {
    if (e !== 'cancel' && e?.msg) ElMessage.error(e.msg)
  }
}

onMounted(() => {
  loadConditionTypes()
  getList()
})
</script>

<style scoped>
.condition-editor {
  width: 100%;
}
.condition-block {
  border: 1px solid var(--el-border-color-light);
  border-radius: 6px;
  padding: 10px 12px;
  margin-bottom: 10px;
}
.condition-block-header {
  display: flex;
  align-items: center;
  gap: 8px;
}
.condition-index {
  font-weight: bold;
}
.condition-actions {
  margin-left: auto;
  display: flex;
  gap: 4px;
}
.condition-params {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 8px;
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
.formula-text {
  background: var(--el-fill-color-light);
  padding: 12px;
  border-radius: 6px;
  font-size: 13px;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 420px;
  overflow: auto;
}
</style>
