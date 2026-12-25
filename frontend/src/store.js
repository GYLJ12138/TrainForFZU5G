import { reactive } from 'vue'
import { api } from './api'

export const WORKSPACES = [
  { key: 'sequencer', label: '排产计划' },
  { key: 'orders', label: '生产工单' },
  { key: 'pod', label: '车间工位' },
  { key: 'resources', label: '设备台账' },
  { key: 'reports', label: '派工报表' },
]

// 克制低饱和企业色板（零荧光）
export const ORDER_PALETTE = [
  '#1B6EC2', '#2E7D6F', '#4A6FA5', '#7B61A6', '#B06A27',
  '#3B7A57', '#6C7A89', '#9C4F6D', '#2A7B88', '#5B6DCD',
  '#8A6D3B', '#4B77BE', '#3F888F', '#8E5B52', '#527A4C',
]

export const store = reactive({
  activeView: 'sequencer',
  requestedDockTab: '',
  overview: null,
  alerts: {
    needs_reschedule: false,
    unscheduled_count: 0,
    rush_unscheduled_count: 0,
    fault_machines: [],
    blocked_tasks_count: 0,
    delayed_tasks_count: 0,
    reasons: [],
  },
  showRushDialog: false,
  showBigscreen: false,
  dataVersion: 0,
})

// 将求解器分钟数（以今日 08:00 开班为起点）换算为车间挂钟时刻
export function minToClock(minutes, withDay = false) {
  const m = Math.max(0, Math.round(Number(minutes || 0)))
  const total = 8 * 60 + m
  const dayOffset = Math.floor(total / (24 * 60))
  const inDay = total % (24 * 60)
  const hh = String(Math.floor(inDay / 60)).padStart(2, '0')
  const mm = String(inDay % 60).padStart(2, '0')
  if (!withDay) return `${hh}:${mm}`
  if (dayOffset === 0) return `今日 ${hh}:${mm}`
  if (dayOffset === 1) return `次日 ${hh}:${mm}`
  return `第${dayOffset + 1}天 ${hh}:${mm}`
}

export function formatDurationHours(minutes) {
  const m = Number(minutes || 0)
  if (m < 60) return `${Math.round(m)} 分钟`
  return `${(m / 60).toFixed(1)} 小时`
}

export function energyToKwh(rawEnergy) {
  const factor = Number(store.overview?.settings?.energy_to_kwh ?? 0.02)
  return Number((Number(rawEnergy || 0) * factor).toFixed(1))
}

export function energyToRmb(rawEnergy) {
  const factor = Number(store.overview?.settings?.energy_to_kwh ?? 0.02)
  const price = Number(store.overview?.settings?.elec_price_rmb ?? 0.85)
  return Number((Number(rawEnergy || 0) * factor * price).toFixed(1))
}

export function navigateTo(view, dockTab = '') {
  if (view !== 'engine' && !WORKSPACES.some((w) => w.key === view)) return
  store.activeView = view
  if (dockTab) store.requestedDockTab = dockTab
}

export async function refreshOverview() {
  const ov = await api.getOverview()
  store.overview = ov
  store.alerts = ov.alerts || store.alerts
  return ov
}

export function bumpDataVersion() {
  store.dataVersion += 1
}

export function statusTagMeta(status) {
  const map = {
    ONLINE: { type: 'success', text: '在线' },
    FAULT: { type: 'danger', text: '故障' },
    MAINTENANCE: { type: 'warning', text: '维保' },
    CHARGING: { type: 'info', text: '充电中' },
    DRAFT: { type: 'warning', text: '待排产' },
    SCHEDULED: { type: 'primary', text: '已排产' },
    IN_PROGRESS: { type: 'primary', text: '在织中' },
    COMPLETED: { type: 'success', text: '已完工' },
    PENDING: { type: 'info', text: '待开工' },
    RUNNING: { type: 'primary', text: '生产中' },
    DONE: { type: 'success', text: '已完工' },
    BLOCKED: { type: 'danger', text: '阻塞' },
    DELAYED: { type: 'warning', text: '异常' },
    NORMAL: { type: 'info', text: '常规' },
    URGENT: { type: 'warning', text: '加急' },
    VIP: { type: 'danger', text: '特急' },
  }
  return map[status] || { type: 'info', text: status || '-' }
}
