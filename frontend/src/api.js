async function request(url, options = {}) {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  const ct = res.headers.get('content-type') || ''
  const data = ct.includes('application/json') ? await res.json() : await res.text()
  if (!res.ok) {
    const detail = data && data.detail ? data.detail : `HTTP ${res.status}`
    throw new Error(detail)
  }
  return data
}

export const api = {
  getOverview: () => request('/api/mes/overview'),
  getWorkshop: () => request('/api/mes/workshop'),
  updateSettings: (payload) =>
    request('/api/mes/settings', { method: 'PUT', body: JSON.stringify(payload) }),
  loadPreset: (presetName) =>
    request('/api/mes/workshop/load-preset', {
      method: 'POST',
      body: JSON.stringify({ preset_name: presetName }),
    }),

  createMachine: (payload) =>
    request('/api/mes/machines', { method: 'POST', body: JSON.stringify(payload) }),
  updateMachine: (id, payload) =>
    request(`/api/mes/machines/${id}`, { method: 'PUT', body: JSON.stringify(payload) }),
  deleteMachine: (id) => request(`/api/mes/machines/${id}`, { method: 'DELETE' }),
  toggleMachineFault: (id, fault, note = '') =>
    request(`/api/mes/machines/${id}/fault`, {
      method: 'POST',
      body: JSON.stringify({ fault, note }),
    }),

  createAgv: (payload) =>
    request('/api/mes/agvs', { method: 'POST', body: JSON.stringify(payload) }),
  updateAgv: (id, payload) =>
    request(`/api/mes/agvs/${id}`, { method: 'PUT', body: JSON.stringify(payload) }),
  updateTransitMatrix: (matrix) =>
    request('/api/mes/transit-matrix', {
      method: 'PUT',
      body: JSON.stringify({ matrix }),
    }),

  listOrders: () => request('/api/mes/orders'),
  createOrder: (payload) =>
    request('/api/mes/orders', { method: 'POST', body: JSON.stringify(payload) }),
  createRushOrder: (payload) =>
    request('/api/mes/orders/rush', { method: 'POST', body: JSON.stringify(payload) }),
  updateOrder: (id, payload) =>
    request(`/api/mes/orders/${id}`, { method: 'PUT', body: JSON.stringify(payload) }),
  deleteOrder: (id) => request(`/api/mes/orders/${id}`, { method: 'DELETE' }),
  setOrderMaterial: (id, materialStatus, materialNote = '') =>
    request(`/api/mes/orders/${id}/material`, {
      method: 'POST',
      body: JSON.stringify({ material_status: materialStatus, material_note: materialNote }),
    }),
  getOrderTravelerCard: (orderId) => request(`/api/mes/orders/${orderId}/traveler-card`),
  getNetworkInfo: () => request('/api/mes/network-info'),
  importOrdersCsv: (csvText) =>
    request('/api/mes/orders/import-csv', {
      method: 'POST',
      body: JSON.stringify({ csv_text: csvText }),
    }),

  runSchedule: (payload) =>
    request('/api/mes/schedules/run', { method: 'POST', body: JSON.stringify(payload) }),
  listSchedules: (limit = 20) => request(`/api/mes/schedules?limit=${limit}`),
  getSchedule: (runId) => request(`/api/mes/schedules/${runId}`),
  publishSchedule: (runId, solutionIdx) =>
    request(`/api/mes/schedules/${runId}/publish`, {
      method: 'POST',
      body: JSON.stringify({ solution_idx: solutionIdx }),
    }),
  reassignScheduleOp: (runId, payload) =>
    request(`/api/mes/schedules/${runId}/reassign`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listDispatch: (params = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== '' && v !== null && v !== undefined) qs.set(k, v)
    })
    return request(`/api/mes/dispatch?${qs.toString()}`)
  },
  dispatchAction: (taskId, action, payload = '') => {
    const body = typeof payload === 'string' ? { action, note: payload } : { action, ...payload }
    return request(`/api/mes/dispatch/${taskId}/action`, {
      method: 'POST',
      body: JSON.stringify(body),
    })
  },

  exportGantt300Dpi: (payload = {}) =>
    request('/api/mes/export/gantt-300dpi', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getYieldReport: () => request('/api/mes/reports/yield'),

  getBenchmarkSummary: () => request('/api/benchmark-summary'),
  getDashboardData: () => request('/api/dashboard-data'),
}
