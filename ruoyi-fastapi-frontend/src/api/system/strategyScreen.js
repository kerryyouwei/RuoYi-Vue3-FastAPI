import request from '@/utils/request'

/** 触发策略选股后台计算 */
export function calculateStrategyScreen(data) {
  return request({
    url: '/stock/strategy-screen/calculate',
    method: 'post',
    data,
    timeout: 600000
  })
}

/** 取消进行中的策略选股计算 */
export function cancelStrategyScreenCalculation() {
  return request({
    url: '/stock/strategy-screen/cancel',
    method: 'post'
  })
}

/** 查询启用中的策略公式下拉 */
export function listEnabledFormulas() {
  return request({
    url: '/stock/strategy-screen/formulas/enabled',
    method: 'get'
  })
}

/** 查询条件类型元数据 */
export function listScreenConditionTypes() {
  return request({
    url: '/stock/strategy-screen/condition-types',
    method: 'get'
  })
}

/** 查询策略选股结果 */
export function listScreenResults(query) {
  return request({
    url: '/stock/strategy-screen/list',
    method: 'get',
    params: query
  })
}

/** 查询最新批次信息 */
export function getLatestScreenBatch(formulaCode) {
  return request({
    url: '/stock/strategy-screen/batch/latest',
    method: 'get',
    params: { formulaCode }
  })
}

/** 入选股票加入股票池 */
export function addScreenToPool(data) {
  return request({
    url: '/stock/strategy-screen/pool/add',
    method: 'post',
    data
  })
}

/** 查询股票池名称列表（复用智能选股的接口） */
export function listStockPoolNames() {
  return request({
    url: '/stock/selector/pool/names',
    method: 'get'
  })
}
