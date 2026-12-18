<template>
  <div class="app-container ai-report-page">
    <el-alert
      v-if="status && !status.apiKeyConfigured"
      type="warning"
      :closable="false"
      show-icon
      class="status-alert"
      title="未检测到 DASHSCOPE_API_KEY，请在后端 .env.dev 或系统环境变量中配置通义千问 API Key 后重启服务"
    />

    <div class="chat-layout">
      <!-- 左侧：内置预设提问 -->
      <div class="preset-panel">
        <div class="panel-title">📊 内置研报提问</div>
        <div
          v-for="q in presetQuestions"
          :key="q.title"
          class="preset-item"
          :class="{ disabled: generating }"
          @click="handlePreset(q)"
        >
          <div class="preset-title">{{ q.title }}</div>
          <div class="preset-desc">{{ q.desc }}</div>
        </div>
        <div class="preset-tip">数据来源：本地研报知识库（688981 / 600519）+ 联网搜索 + 实时行情</div>
      </div>

      <!-- 右侧：对话区 -->
      <div class="chat-panel">
        <div ref="messagesRef" class="chat-messages">
          <div v-if="messages.length === 0" class="chat-empty">
            <el-empty description="选择左侧预设提问，或直接输入你想研究的股票 / 行业问题" />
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
                    <span class="tool-detail">{{ p.detail }}</span>
                  </div>
                </div>
                <div v-if="msg.streaming && !msg.content" class="thinking">
                  <el-icon class="is-loading"><Loading /></el-icon>
                  <span>正在调用工具收集研报数据，请稍候…</span>
                </div>
                <div v-if="msg.content" class="markdown-body" v-html="renderMarkdown(msg.content)"></div>
                <div v-if="msg.streaming && msg.content" class="typing-cursor">▍</div>
                <div v-if="msg.error" class="error-text">⚠️ {{ msg.error }}</div>
              </div>
            </div>
          </template>
        </div>

        <div class="chat-input">
          <el-input
            v-model="input"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="输入问题，如：给中芯国际写一份五步法深度研报（Enter 发送，Shift+Enter 换行）"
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

<script setup name="AiReport">
import { nextTick, onMounted, reactive, ref } from 'vue'
import { Marked } from 'marked'
import DOMPurify from 'dompurify'
import { Loading } from '@element-plus/icons-vue'
import { askAiReport, getAiReportStatus } from '@/api/system/aiReport'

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

// ---- 内置预设提问（与 Agent 本地数据对齐）----
const presetQuestions = [
  {
    title: '中芯国际 · 五步法深度研报',
    desc: '信息差→逻辑差→预期差→催化剂→结论闭环',
    question: '请用国泰君安五步法给中芯国际(688981)写一份深度研报'
  },
  {
    title: '贵州茅台 · 三季报速评',
    desc: '基于本地三季报知识库快速点评',
    question: '请基于贵州茅台(600519)最新三季报，写一份财报速评研报'
  },
  {
    title: '财务指标趋势分析',
    desc: '毛利率 / ROE / 负债率 5年趋势',
    question: '请分析贵州茅台(600519)近5年核心财务指标趋势（毛利率/ROE/负债率）'
  },
  {
    title: '双龙头横向对比',
    desc: '中芯国际 vs 贵州茅台',
    question: '请横向对比中芯国际(688981)与贵州茅台(600519)的经营状况和盈利能力'
  },
  {
    title: '实时行情解读',
    desc: '最近20个交易日日线走势',
    question: '请获取中芯国际(688981.SH)最近20个交易日日线行情并解读走势'
  }
]

// ---- 会话状态 ----
const sessionId = crypto.randomUUID()
const messages = reactive([])
const input = ref('')
const generating = ref(false)
const status = ref(null)
const messagesRef = ref(null)
let abortController = null

onMounted(async () => {
  try {
    const res = await getAiReportStatus()
    status.value = res.data
  } catch {
    status.value = null
  }
})

function scrollToBottom() {
  nextTick(() => {
    if (messagesRef.value) {
      messagesRef.value.scrollTop = messagesRef.value.scrollHeight
    }
  })
}

function handlePreset(q) {
  if (generating.value) return
  input.value = q.question
  handleSend()
}

function handleSend() {
  const question = input.value.trim()
  if (!question || generating.value) return
  input.value = ''
  messages.push({ role: 'user', content: question })
  const target = reactive({ role: 'assistant', content: '', progress: [], streaming: true, error: '' })
  messages.push(target)
  generating.value = true
  abortController = new AbortController()

  askAiReport({
    sessionId,
    question,
    signal: abortController.signal,
    onEvent(event, payload) {
      if (event === 'progress') {
        target.progress.push({ tool: payload.tool, detail: payload.detail })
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
      scrollToBottom()
    })
}

function handleStop() {
  if (abortController) abortController.abort()
}
</script>

<style lang="scss" scoped>
.ai-report-page {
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

// ---- 左侧预设面板 ----
.preset-panel {
  width: 280px;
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

  .preset-item {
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

    &.disabled {
      opacity: 0.5;
      cursor: not-allowed;
    }

    .preset-title {
      font-size: 13px;
      font-weight: 600;
      color: #303133;
      margin-bottom: 4px;
    }

    .preset-desc {
      font-size: 12px;
      color: #909399;
    }
  }

  .preset-tip {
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

// ---- 研报 Markdown 样式（v-html 内容需 :deep）----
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
