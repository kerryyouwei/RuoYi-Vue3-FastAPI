import request from '@/utils/request'
import { getToken } from '@/utils/auth'

// 查询智能体分类清单（含就绪/运行状态）
export function getAgentCategoryList() {
  return request({
    url: '/agent/category/list',
    method: 'get'
  })
}

/**
 * 流式调用智能体（SSE，POST 请求需用 fetch 手动解析事件流）
 *
 * @param {Object} params
 * @param {string} params.agentKey 智能体标识（content-builder / deep-research / text-to-sql）
 * @param {string} params.sessionId 会话ID（前端生成UUID，同一智能体多轮对话共用）
 * @param {string} params.message 任务/消息内容
 * @param {Function} params.onEvent 事件回调 onEvent(event, payload)
 * @param {AbortSignal} [params.signal] 中断信号
 */
export function chatAgent({ agentKey, sessionId, message, onEvent, signal }) {
  return fetch(import.meta.env.VITE_APP_BASE_API + `/agent/chat/${agentKey}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: 'Bearer ' + getToken()
    },
    body: JSON.stringify({ session_id: sessionId, message }),
    signal
  }).then(response => {
    if (!response.ok || !response.body) {
      return response.text().then(text => {
        throw new Error(text || `请求失败(${response.status})`)
      })
    }
    const reader = response.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''

    function handleBlock(block) {
      let event = 'message'
      const dataLines = []
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) {
          event = line.slice(6).trim()
        } else if (line.startsWith('data:')) {
          dataLines.push(line.slice(5).trimStart())
        }
      }
      if (!dataLines.length) return
      let payload = {}
      try {
        payload = JSON.parse(dataLines.join('\n'))
      } catch {
        payload = { raw: dataLines.join('\n') }
      }
      if (onEvent) onEvent(event, payload)
    }

    function pump() {
      return reader.read().then(({ done, value }) => {
        if (done) return
        buffer += decoder.decode(value, { stream: true })
        let idx
        while ((idx = buffer.indexOf('\n\n')) !== -1) {
          const block = buffer.slice(0, idx)
          buffer = buffer.slice(idx + 2)
          if (block.trim()) handleBlock(block)
        }
        return pump()
      })
    }

    return pump()
  })
}
