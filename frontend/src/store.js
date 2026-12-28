import { reactive } from 'vue'
import { api } from './api'

export const WORKSPACES = [
  { key: 'cockpit', label: '车间总览' },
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

export const ROLES = [
  { key: 'planner', label: '排产员', short: '排', code: 'P01', bg: '#0070f2' },
  { key: 'operator', label: '车间机台长', short: '工', code: 'W01', bg: '#256f3a' },
  { key: 'admin', label: '系统管理员', short: '管', code: 'A00', bg: '#1d2d3e' },
]

function detectInitialRole() {
  if (typeof window === 'undefined') return 'planner'
  const qsRole = new URLSearchParams(window.location.search).get('role')
  if (qsRole && ROLES.some((r) => r.key === qsRole)) return qsRole
  const saved = window.localStorage.getItem('mes_role')
  return saved && ROLES.some((r) => r.key === saved) ? saved : 'planner'
}

function detectInitialTouch(role) {
  if (typeof window === 'undefined') return false
  const qsTouch = new URLSearchParams(window.location.search).get('touch')
  if (qsTouch === '1') return true
  if (qsTouch === '0') return false
  const saved = window.localStorage.getItem('mes_touch')
  if (saved === '1') return true
  if (saved === '0') return false
  return role === 'operator'
}

const initialRole = detectInitialRole()
const initialTouch = detectInitialTouch(initialRole)

export const store = reactive({
  activeView: initialRole === 'operator' ? 'pod' : 'cockpit',
  requestedDockTab: '',
  role: initialRole,
  touchMode: initialTouch,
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
  showLanDialog: false,
  dataVersion: 0,
})

export function visibleWorkspaces() {
  if (store.role === 'operator') {
    return WORKSPACES.filter((w) => w.key === 'pod' || w.key === 'orders')
  }
  return WORKSPACES
}

export function canAccessEngine() {
  return store.role === 'admin'
}

export function canManageOrders() {
  return store.role !== 'operator'
}

export function canEditMasterData() {
  return store.role === 'admin'
}

export function setRole(role) {
  if (!ROLES.some((r) => r.key === role)) return
  store.role = role
  if (typeof window !== 'undefined') window.localStorage.setItem('mes_role', role)
  if (role === 'operator') {
    setTouchMode(true)
    if (!visibleWorkspaces().some((w) => w.key === store.activeView)) {
      store.activeView = 'pod'
    }
  } else {
    setTouchMode(false)
    if (store.activeView === 'engine' && !canAccessEngine()) {
      store.activeView = 'cockpit'
    }
  }
}

export function setTouchMode(enabled) {
  store.touchMode = Boolean(enabled)
  if (typeof window !== 'undefined') window.localStorage.setItem('mes_touch', enabled ? '1' : '0')
}

// 将求解器分钟数（以车间开班时刻为起点）换算为挂钟时刻
export function minToClock(minutes, withDay = false) {
  const startH = Number(store.overview?.settings?.shift_start_hour ?? 8)
  const m = Math.max(0, Math.round(Number(minutes || 0)))
  const total = startH * 60 + m
  const dayOffset = Math.floor(total / (24 * 60))
  const inDay = total % (24 * 60)
  const hh = String(Math.floor(inDay / 60)).padStart(2, '0')
  const mm = String(inDay % 60).padStart(2, '0')
  if (!withDay) return `${hh}:${mm}`
  if (dayOffset === 0) return `今日 ${hh}:${mm}`
  if (dayOffset === 1) return `次日 ${hh}:${mm}`
  return `第${dayOffset + 1}天 ${hh}:${mm}`
}

export function colorGroupMeta(cg) {
  const map = {
    LIGHT: { text: '浅色', color: '#e8eef5', border: '#c5d2e0' },
    MEDIUM: { text: '中色', color: '#d0dae5', border: '#9eb0c4' },
    DARK: { text: '深色', color: '#2f4052', border: '#1d2d3e' },
  }
  return map[cg] || map.MEDIUM
}

export function materialTagMeta(ms) {
  const map = {
    READY: { type: 'success', text: '已齐套' },
    PARTIAL: { type: 'warning', text: '部分到料' },
    SHORTAGE: { type: 'danger', text: '缺料' },
  }
  return map[ms] || map.READY
}

export function touTierForHour(hour) {
  const sched = store.overview?.settings?.tou_schedule || []
  const h = ((Math.floor(hour) % 24) + 24) % 24
  for (const seg of sched) {
    if (h >= seg.start_hour && h < seg.end_hour) {
      return seg.tier || 'FLAT'
    }
  }
  return 'FLAT'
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
  if (view === 'engine' && !canAccessEngine()) return
  if (view !== 'engine' && !visibleWorkspaces().some((w) => w.key === view)) return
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
