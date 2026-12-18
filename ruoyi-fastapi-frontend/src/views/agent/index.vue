<template>
  <div class="app-container agent-page">
    <el-alert
      v-if="categoryData && !categoryData.apiKeyConfigured"
      type="warning"
      :closable="false"
      show-icon
      class="status-alert"
      title="未检测到 DASHSCOPE_API_KEY，请在后端 .env.dev 或系统环境变量中配置通义千问 API Key 后重启服务"
    />

    <div class="chat-layout">
      <!-- 左侧：智能体分类 -->
      <div class="category-panel">
        <div class="panel-title">🤖 智能体分类</div>
        <template v-for="category in categories" :key="category.key">
          <div class="category-name">
            <span>{{ category.name }}</span>
            <span class="category-count">{{ category.agents.length }} 个智能体</span>
          </div>
          <div
            v-for="agent in category.agents"
            :key="agent.key"
            class="agent-item"
            :class="{ active: agent.key === currentAgent.key, disabled: generating }"
            @click="handleSelectAgent(agent)"
          >
            <div class="agent-title">
              <span class="agent-name">{{ agent.name }}</span>
              <span class="agent-status" :class="agentStatusClass(agent)">{{ agentStatusText(agent) }}</span>
            </div>
            <div class="agent-desc">{{ agent.description }}</div>
            <div class="agent-model">{{ agent.model }}</div>
          </div>
        </template>
        <div class="category-tip">基于 nanobot 框架构建，支持多轮会话、工具调用与流式输出</div>
      </div>

      <!-- 右侧：对话测试区 -->
      <div class="chat-panel">
        <div class="chat-header">
          <div class="chat-agent-info">
            <span class="chat-agent-name">{{ currentAgent.name }}</span>
            <span class="chat-agent-key">{{ currentAgent.key }}</span>
          </div>
          <el-button size="small" round :disabled="generating" @click="handleClearSession">清空会话</el-button>
        </div>

        <div ref="messagesRef" class="chat-messages">
          <div v-if="messages.length === 0" class="chat-empty">
            <el-empty :description="`与「${currentAgent.name}」对话，或点击下方示例任务开始测试`" />
          </div>
          <template v-for="(msg, index) in messages" :key="index">
            <div v-if="msg.role === 'user'" class="msg-row user">
              <div class="bubble user-bubble">{{ msg.content }}</div>
            </div>
            <div v-else class="msg-row assistant">
              <div class="bubble assistant-bubble">
                <div v-if="msg.progress.length" class="progress-list">
                  <div v-for="(p, pi) in msg.progress" :key="pi" class="progress-item">
                    <span class="tool-tag">{{ p.tool }}</span>
                    <span v-if="p.isSql" class="tool-detail">执行 SQL 查询</span>
                    <span v-else class="tool-detail">{{ p.detail }}</span>
                  </div>
                </div>
                <div v-if="msg.sqlList.length" class="sql-record">
                  <el-collapse v-if="msg.sqlList.length > 1">
                    <el-collapse-item :title="`SQL 查询记录（${msg.sqlList.length} 条）`">
                      <div v-for="(s, si) in msg.sqlList.slice(0, -1)" :key="si" class="sql-code">{{ s }}</div>
                    </el-collapse-item>
                  </el-collapse>
                  <div v-if="msg.content" class="final-sql">
                    <div class="final-sql-title">🏁 最终执行 SQL</div>
                    <pre class="final-sql-code">{{ msg.sqlList[msg.sqlList.length - 1] }}</pre>
                  </div>
                </div>
                <div v-if="msg.toolResults.length" class="tool-result-list">
                  <el-collapse>
                    <el-collapse-item title="工具执行结果">
                      <div v-for="(t, ti) in msg.toolResults" :key="ti" class="tool-result-item">{{ t }}</div>
                    </el-collapse-item>
                  </el-collapse>
                </div>
                <div v-if="msg.streaming && !msg.content" class="thinking">
                  <el-icon class="is-loading"><Loading /></el-icon>
                  <span>智能体思考与调用工具中，请稍候…</span>
                </div>
                <div v-if="msg.content" class="markdown-body" v-html="renderMarkdown(msg.content)"></div>
                <div v-if="getLatestTable(msg)" class="result-tables">
                  <div class="result-table">
                    <div class="result-table-title">
                      📊 查询结果（{{ getLatestTable(msg).rows.length }} 行）
                      <span v-if="getLatestTable(msg).note" class="result-table-note">{{ getLatestTable(msg).note }}</span>
                    </div>
                    <el-table :data="toTableData(getLatestTable(msg))" border size="small" max-height="360">
                      <el-table-column
                        v-for="(c, ci) in getLatestTable(msg).columns"
                        :key="ci"
                        :prop="'c' + ci"
                        :label="c"
                        min-width="120"
                        show-overflow-tooltip
                      />
                    </el-table>
                  </div>
                </div>
                <div v-if="msg.streaming && msg.content" class="typing-cursor">▍</div>
                <div v-if="msg.error" class="error-text">⚠️ {{ msg.error }}</div>
              </div>
            </div>
          </template>
        </div>

        <div class="example-bar">
          <span class="example-label">示例任务：</span>
          <el-tag
            class="example-tag"
            type="info"
            effect="plain"
            :class="{ disabled: generating }"
            @click="handleExample(currentAgent.example)"
          >{{ currentAgent.example }}</el-tag>
        </div>

        <div class="chat-input">
          <el-input
            v-model="input"
            type="textarea"
            :rows="2"
            resize="none"
            :placeholder="`向「${currentAgent.name}」下发任务（Enter 发送，Shift+Enter 换行）`"
            :disabled="generating"
            @keydown.enter.exact.prevent="handleSend"
          />
          <div class="input-actions">
            <el-button v-if="generating" type="danger" plain round @click="handleStop">停止生成</el-button>
            <el-button v-else type="primary" round :disabled="!input.trim()" @click="handleSend">发送</el-button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup name="Agent">
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { Marked } from 'marked'
import DOMPurify from 'dompurify'
import { Loading } from '@element-plus/icons-vue'
import { chatAgent, getAgentCategoryList } from '@/api/agent'

// ---- Markdown 渲染 ----
const marked = new Marked()
marked.use({ gfm: true, breaks: true })
function renderMarkdown(text) {
  try {
    return DOMPurify.sanitize(marked.parse(text))
  } catch {
    return ''
  }
}

// ---- 分类与智能体状态 ----
const categoryData = ref(null)
const categories = computed(() => categoryData.value?.categories || [])
const currentAgent = ref({
  key: '',
  name: '智能体',
  description: '',
  example: ''
})

// 每个智能体独立会话，互不干扰
const sessionMap = reactive({})
const messages = reactive([])
const input = ref('')
const generating = ref(false)
const messagesRef = ref(null)
let abortController = null

onMounted(async () => {
  try {
    const res = await getAgentCategoryList()
    categoryData.value = res.data
    const firstCategory = categories.value[0]
    if (firstCategory?.agents?.length) {
      handleSelectAgent(firstCategory.agents[0])
    }
  } catch {
    categoryData.value = null
  }
})

function agentStatusClass(agent) {
  if (agent.busy) return 'busy'
  return agent.ready ? 'ready' : 'idle'
}

function agentStatusText(agent) {
  if (agent.busy) return '运行中'
  return agent.ready ? '已就绪' : '待加载'
}

function getSessionId(agentKey) {
  if (!sessionMap[agentKey]) {
    sessionMap[agentKey] = crypto.randomUUID()
  }
  return sessionMap[agentKey]
}

function scrollToBottom() {
  nextTick(() => {
    if (messagesRef.value) {
      messagesRef.value.scrollTop = messagesRef.value.scrollHeight
    }
  })
}

function handleSelectAgent(agent) {
  if (generating.value) return
  currentAgent.value = agent
  // 切换智能体时加载其独立会话（保留各自上下文）
  messages.splice(0, messages.length, ...(sessionMessages[agent.key] || []))
  scrollToBottom()
}

// 按智能体维度缓存消息，切换时恢复
const sessionMessages = reactive({})

function snapshotMessages(agentKey) {
  sessionMessages[agentKey] = messages.map(m => ({
    ...m,
    progress: [...(m.progress || [])],
    sqlList: [...(m.sqlList || [])],
    tables: [...(m.tables || [])]
  }))
}

// 将 {columns, rows} 转为 el-table 行数据格式
function toTableData(t) {
  return (t.rows || []).map(row => {
    const item = {}
    ;(t.columns || []).forEach((_, i) => {
      item['c' + i] = row[i] ?? ''
    })
    return item
  })
}

// 只取最后一次查询的结果表格（中间探索过程的表格不展示）
function getLatestTable(msg) {
  return msg.tables && msg.tables.length ? msg.tables[msg.tables.length - 1] : null
}

function handleExample(example) {
  if (generating.value || !example) return
  input.value = example
  handleSend()
}

function handleClearSession() {
  if (generating.value) return
  const agentKey = currentAgent.value.key
  sessionMap[agentKey] = crypto.randomUUID()
  sessionMessages[agentKey] = []
  messages.splice(0, messages.length)
}

function handleSend() {
  const question = input.value.trim()
  const agent = currentAgent.value
  if (!question || generating.value || !agent.key) return
  input.value = ''
  messages.push({ role: 'user', content: question })
  const target = reactive({ role: 'assistant', content: '', progress: [], toolResults: [], sqlList: [], tables: [], streaming: true, error: '' })
  messages.push(target)
  generating.value = true
  abortController = new AbortController()

  chatAgent({
    agentKey: agent.key,
    sessionId: getSessionId(agent.key),
    message: question,
    signal: abortController.signal,
    onEvent(event, payload) {
      if (event === 'progress') {
        target.progress.push({ tool: payload.tool, detail: payload.detail, isSql: payload.isSql })
        scrollToBottom()
      } else if (event === 'sql') {
        target.sqlList.push(payload.sql)
        scrollToBottom()
      } else if (event === 'table') {
        target.tables.push(payload)
        scrollToBottom()
      } else if (event === 'tool_result') {
        target.toolResults.push(payload.content)
        scrollToBottom()
      } else if (event === 'delta') {
        target.content += payload.text
        scrollToBottom()
      } else if (event === 'done') {
        if (payload.content && !target.content) target.content = payload.content
      } else if (event === 'error') {
        target.error = payload.message
      }
    }
  })
    .catch(e => {
      if (e.name === 'AbortError') {
        target.error = target.error || '已停止生成'
      } else {
        target.error = e.message || '网络请求失败'
      }
    })
    .finally(() => {
      target.streaming = false
      generating.value = false
      abortController = null
      snapshotMessages(agent.key)
      scrollToBottom()
    })
}

function handleStop() {
  if (abortController) abortController.abort()
}
</script>

<style lang="scss" scoped>
.agent-page {
  height: calc(100vh - 110px);
  min-height: 560px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.status-alert {
  margin-bottom: 12px;
}

.chat-layout {
  flex: 1;
  display: flex;
  gap: 16px;
  min-height: 0;
}

// ---- 左侧分类面板 ----
.category-panel {
  width: 300px;
  flex-shrink: 0;
  background: #f8f9fb;
  border: 1px solid #e8eaee;
  border-radius: 12px;
  padding: 16px 14px;
  overflow-y: auto;

  .panel-title {
    font-size: 15px;
    font-weight: 600;
    color: #303133;
    margin-bottom: 12px;
  }

  .category-name {
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 13px;
    font-weight: 600;
    color: #409eff;
    background: #ecf5ff;
    border-radius: 6px;
    padding: 6px 10px;
    margin-bottom: 8px;

    .category-count {
      font-size: 11px;
      font-weight: 400;
      color: #909399;
    }
  }

  .agent-item {
    background: #fff;
    border: 1px solid #e8eaee;
    border-radius: 10px;
    padding: 12px;
    margin-bottom: 10px;
    cursor: pointer;
    transition: all 0.2s;

    &:hover {
      border-color: #409eff;
      box-shadow: 0 2px 8px rgba(64, 158, 255, 0.15);
    }

    &.active {
      border-color: #409eff;
      background: #f0f7ff;
    }

    &.disabled {
      opacity: 0.5;
      cursor: not-allowed;
    }

    .agent-title {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 4px;

      .agent-name {
        font-size: 13px;
        font-weight: 600;
        color: #303133;
      }

      .agent-status {
        font-size: 11px;
        border-radius: 4px;
        padding: 0 6px;

        &.ready {
          color: #67c23a;
          background: #f0f9eb;
        }

        &.idle {
          color: #909399;
          background: #f4f4f5;
        }

        &.busy {
          color: #e6a23c;
          background: #fdf6ec;
        }
      }
    }

    .agent-desc {
      font-size: 12px;
      color: #909399;
      line-height: 1.5;
    }

    .agent-model {
      font-size: 11px;
      color: #c0c4cc;
      margin-top: 4px;
      font-family: monospace;
    }
  }

  .category-tip {
    font-size: 11px;
    color: #c0c4cc;
    line-height: 1.6;
    margin-top: 12px;
  }
}

// ---- 右侧对话区 ----
.chat-panel {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: #fff;
  border: 1px solid #e8eaee;
  border-radius: 12px;
  overflow: hidden;
}

.chat-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 16px;
  border-bottom: 1px solid #e8eaee;

  .chat-agent-info {
    display: flex;
    align-items: center;
    gap: 8px;

    .chat-agent-name {
      font-size: 14px;
      font-weight: 600;
      color: #303133;
    }

    .chat-agent-key {
      font-size: 11px;
      color: #909399;
      font-family: monospace;
      background: #f4f4f5;
      border-radius: 4px;
      padding: 1px 6px;
    }
  }
}

.chat-messages {
  flex: 1;
  overflow-y: auto;
  padding: 20px;
}

.chat-empty {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
}

.msg-row {
  display: flex;
  margin-bottom: 16px;

  &.user {
    justify-content: flex-end;

    .user-bubble {
      background: #409eff;
      color: #fff;
      border-radius: 12px 12px 2px 12px;
    }
  }

  &.assistant {
    justify-content: flex-start;

    .assistant-bubble {
      background: #f8f9fb;
      border: 1px solid #e8eaee;
      border-radius: 12px 12px 12px 2px;
      max-width: 100%;
    }
  }
}

.bubble {
  padding: 12px 16px;
  font-size: 14px;
  line-height: 1.7;
  word-break: break-word;
}

// ---- 工具调用进度 ----
.progress-list {
  margin-bottom: 10px;
  border-left: 3px solid #dcdfe6;
  padding-left: 10px;

  .progress-item {
    font-size: 12px;
    color: #909399;
    line-height: 1.9;
  }

  .tool-tag {
    display: inline-block;
    background: #ecf5ff;
    color: #409eff;
    border-radius: 4px;
    padding: 0 6px;
    margin-right: 8px;
    font-size: 11px;
    font-family: monospace;
  }

  .tool-detail {
    max-width: 480px;
    display: inline-block;
    vertical-align: bottom;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.tool-result-list {
  margin-bottom: 10px;

  .tool-result-item {
    font-size: 12px;
    color: #606266;
    background: #f5f7fa;
    border-radius: 4px;
    padding: 6px 8px;
    margin-bottom: 6px;
    white-space: pre-wrap;
    word-break: break-all;
    font-family: Consolas, Monaco, monospace;
  }

  :deep(.el-collapse-item__header) {
    font-size: 12px;
    color: #909399;
    height: 32px;
  }
}

// ---- SQL 查询记录与最终 SQL ----
.sql-record {
  margin-bottom: 10px;

  :deep(.el-collapse-item__header) {
    font-size: 12px;
    color: #909399;
    height: 32px;
  }

  .sql-code {
    font-size: 12px;
    color: #606266;
    background: #f5f7fa;
    border-radius: 4px;
    padding: 6px 8px;
    margin-bottom: 6px;
    white-space: pre-wrap;
    word-break: break-all;
    font-family: Consolas, Monaco, monospace;
  }

  .final-sql {
    margin-top: 8px;

    .final-sql-title {
      font-size: 12px;
      font-weight: 600;
      color: #67c23a;
      margin-bottom: 4px;
    }

    .final-sql-code {
      margin: 0;
      background: #282c34;
      color: #98c379;
      border-radius: 8px;
      padding: 10px 12px;
      font-size: 12px;
      font-family: Consolas, Monaco, monospace;
      white-space: pre-wrap;
      word-break: break-all;
      overflow-x: auto;
    }
  }
}

.thinking {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #909399;
  font-size: 13px;
}

.typing-cursor {
  color: #409eff;
  animation: blink 1s step-start infinite;
}

@keyframes blink {
  50% {
    opacity: 0;
  }
}

.error-text {
  color: #f56c6c;
  font-size: 13px;
  margin-top: 6px;
}

// ---- 示例任务 ----
.example-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  border-top: 1px dashed #e8eaee;
  background: #fafbfc;

  .example-label {
    font-size: 12px;
    color: #909399;
    flex-shrink: 0;
  }

  .example-tag {
    cursor: pointer;

    &.disabled {
      opacity: 0.5;
      cursor: not-allowed;
    }
  }
}

// ---- Markdown 样式（v-html 内容需 :deep）----
.markdown-body {
  :deep(h1) {
    font-size: 20px;
    font-weight: 700;
    color: #1f2d3d;
    border-bottom: 2px solid #409eff;
    padding-bottom: 8px;
    margin: 18px 0 12px;
  }

  :deep(h2) {
    font-size: 17px;
    font-weight: 600;
    color: #1f2d3d;
    border-left: 4px solid #409eff;
    padding-left: 10px;
    margin: 16px 0 10px;
  }

  :deep(h3) {
    font-size: 15px;
    font-weight: 600;
    color: #303133;
    margin: 14px 0 8px;
  }

  :deep(p) {
    margin: 8px 0;
    color: #303133;
  }

  :deep(ul),
  :deep(ol) {
    padding-left: 22px;
    margin: 8px 0;
  }

  :deep(li) {
    margin: 4px 0;
    color: #303133;
  }

  :deep(strong) {
    color: #1f2d3d;
  }

  :deep(blockquote) {
    border-left: 4px solid #e6a23c;
    background: #fdf6ec;
    padding: 10px 14px;
    margin: 10px 0;
    color: #7a6a45;
    border-radius: 0 6px 6px 0;
  }

  :deep(table) {
    border-collapse: collapse;
    width: 100%;
    margin: 12px 0;
    font-size: 13px;

    th {
      background: #f5f7fa;
      color: #303133;
      font-weight: 600;
      border: 1px solid #dcdfe6;
      padding: 8px 10px;
      text-align: left;
    }

    td {
      border: 1px solid #e8eaee;
      padding: 7px 10px;
      color: #303133;
    }

    tr:nth-child(even) td {
      background: #fafbfc;
    }
  }

  :deep(code) {
    background: #f5f7fa;
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 12px;
    font-family: Consolas, Monaco, monospace;
    color: #c7254e;
  }

  :deep(pre) {
    background: #282c34;
    border-radius: 8px;
    padding: 12px;
    overflow-x: auto;

    code {
      background: transparent;
      color: #abb2bf;
      padding: 0;
    }
  }

  :deep(hr) {
    border: none;
    border-top: 1px dashed #dcdfe6;
    margin: 14px 0;
  }

  :deep(a) {
    color: #409eff;
  }
}

// ---- 查询结果统计表格 ----
.result-tables {
  margin-top: 12px;

  .result-table {
    margin-bottom: 12px;

    &:last-child {
      margin-bottom: 0;
    }

    .result-table-title {
      font-size: 12px;
      font-weight: 600;
      color: #409eff;
      margin-bottom: 6px;

      .result-table-note {
        font-weight: 400;
        color: #e6a23c;
        margin-left: 8px;
      }
    }

    :deep(.el-table) {
      font-size: 12px;
    }
  }
}

// ---- 输入区 ----
.chat-input {
  border-top: 1px solid #e8eaee;
  padding: 12px 16px;
  background: #fff;

  .input-actions {
    margin-top: 8px;
    display: flex;
    justify-content: flex-end;
  }
}
</style>
