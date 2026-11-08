import request from '@/utils/request'

/** 分页查询策略公式 */
export function listStrategyFormula(query) {
  return request({
    url: '/stock/strategy-formula/list',
    method: 'get',
    params: query
  })
}

/** 查询策略公式详情 */
export function getStrategyFormula(formulaCode) {
  return request({
    url: `/stock/strategy-formula/${formulaCode}`,
    method: 'get'
  })
}

/** 查询条件类型元数据 */
export function listConditionTypes() {
  return request({
    url: '/stock/strategy-formula/condition-types',
    method: 'get'
  })
}

/** 新增策略公式 */
export function addStrategyFormula(data) {
  return request({
    url: '/stock/strategy-formula',
    method: 'post',
    data
  })
}

/** 编辑策略公式 */
export function updateStrategyFormula(data) {
  return request({
    url: '/stock/strategy-formula',
    method: 'put',
    data
  })
}

/** 启用/停用策略公式 */
export function changeFormulaStatus(data) {
  return request({
    url: '/stock/strategy-formula/status',
    method: 'put',
    data
  })
}

/** 删除策略公式 */
export function delStrategyFormula(formulaCode) {
  return request({
    url: `/stock/strategy-formula/${formulaCode}`,
    method: 'delete'
  })
}
