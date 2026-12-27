<template>
  <div style="display: flex; flex-direction: column; gap: 10px;">
    <!-- 车间业务排产工具栏（零学术术语） -->
    <div class="sap-toolbar">
      <div class="sap-toolbar-group">
        <el-button type="primary" size="small" :icon="VideoPlay" :loading="solving" :disabled="solving" @click="startAutoSchedule">
          {{ solving ? '排产计算中...' : '一键智能排产' }}
        </el-button>
        <el-checkbox v-model="respectLocked" size="small">保留已开工工序</el-checkbox>
        <div class="sap-vrule"></div>
        <el-select
          v-model="selectedRunId"
          size="small"
          placeholder="排产记录"
          style="width: 195px;"
          @change="handleSelectHistory"
        >
          <el-option
            v-for="r in historyRuns"
            :key="r.run_id"
            :label="`${r.run_id}${r.is_published ? '（已下发）' : ''}`"
            :value="r.run_id"
          />
        </el-select>
      </div>

      <div class="sap-toolbar-group">
        <div v-if="businessPlans.length" class="sap-segmented">
          <button
            v-for="plan in businessPlans"
            :key="plan.idx"
            type="button"
            class="sap-seg-btn"
            :class="{ active: selectedSolIdx === plan.idx }"
            @click="selectSolution(plan.idx)"
          >
            {{ plan.shortLabel }}
          </button>
        </div>
        <el-button
          size="small"
          :icon="Promotion"
          :disabled="!activeSol"
          :loading="publishing"
          @click="handlePublish"
        >
          下发车间派工
        </el-button>
        <el-button
          size="small"
          :icon="Download"
          :disabled="!activeSol"
          :loading="exporting"
          @click="handleExportGantt"
        >
          导出甘特图
        </el-button>
      </div>
    </div>

    <!-- 排产进度条 -->
    <div v-if="solving" class="sap-section-pad" style="padding: 8px 14px;">
      <div style="display: flex; align-items: center; gap: 12px;">
        <el-progress :percentage="progressPct" :stroke-width="6" style="flex: 1;" />
        <span class="sap-meta-text">正在生成最优排产方案...</span>
      </div>
    </div>

    <!-- 车间 4 项业务摘要条 -->
    <div v-if="activeSol" class="sap-summary-bar">
      <div class="sap-summary-cell">
        <div class="sap-summary-label">预计全部了机</div>
        <div class="sap-summary-value">{{ minToClock(activeSol.cmax, true) }}</div>
        <div class="sap-summary-sub">总跨度 {{ formatDurationHours(activeSol.cmax) }}</div>
      </div>
      <div class="sap-summary-cell">
        <div class="sap-summary-label">订单按期交付</div>
        <div class="sap-summary-value" :class="{ warn: onTimeStats.late > 0 }">
          {{ onTimeStats.ok }} / {{ onTimeStats.total }} 单
        </div>
        <div class="sap-summary-sub">
          {{ onTimeStats.late > 0 ? `${onTimeStats.late} 单延误预警` : '全部订单按期' }}
        </div>
      </div>
      <div class="sap-summary-cell">
        <div class="sap-summary-label">预计当班电费</div>
        <div class="sap-summary-value">¥{{ activeSol.estimated_cost_rmb }}</div>
        <div class="sap-summary-sub">{{ touSummaryText }}</div>
      </div>
      <div class="sap-summary-cell">
        <div class="sap-summary-label">换款停台与瓶颈</div>
        <div class="sap-summary-value" :class="{ danger: (store.alerts.fault_machines?.length || 0) > 0 }">
          {{ changeoverCount }} 次 / {{ activeSol.total_changeover_time }} 分
        </div>
        <div class="sap-summary-sub">
          {{ bottleneckLabel }}
        </div>
      </div>
    </div>

    <!-- 全宽排产甘特图（支持语义图标、主从联动高亮与人工微调改派） -->
    <GanttPanel
      v-if="activeSol"
      :solution="activeSol"
      :orders="allOrders"
      :editable="true"
      :reassigning="reassigning"
      :highlight-machine-id="highlightMachineId"
      :highlight-order-code="highlightOrderCode"
      height="315px"
      @reassign="handleReassign"
      @clear-highlight="clearHighlight"
    />

    <div v-else class="sap-section-pad" style="padding: 48px 24px; text-align: center;">
      <p style="font-size: 14px; font-weight: 600; margin: 0 0 12px;">当前尚无排产计划</p>
      <el-button type="primary" :loading="solving" @click="startAutoSchedule">一键智能排产</el-button>
    </div>

    <!-- 底部 3 个纯车间业务页签 -->
    <div v-if="activeSol" class="sap-dock">
      <div class="sap-dock-bar">
        <div class="sap-dock-tabs">
          <button
            type="button"
            class="sap-dock-tab"
            :class="{ active: dockTab === 'plans' }"
            @click="switchDockTab('plans')"
          >
            三套排产方案对比
          </button>
          <button
            type="button"
            class="sap-dock-tab"
            :class="{ active: dockTab === 'load' }"
            @click="switchDockTab('load')"
          >
            机台负荷与电费明细
          </button>
          <button
            type="button"
            class="sap-dock-tab"
            :class="{ active: dockTab === 'risk' }"
            @click="switchDockTab('risk')"
          >
            交期风险与异常处理<span v-if="riskItems.length" class="sap-nav-count"> ({{ riskItems.length }})</span>
          </button>
        </div>

        <span class="sap-meta-text">
          当前方案：{{ currentPlanLabel }}{{ isCurrentPublished ? ' · 已下发车间' : ' · 待下发' }}
        </span>
      </div>

      <!-- Tab 1: 三套业务方案对比（把多目标权衡翻译成车间人话） -->
      <div v-show="dockTab === 'plans'" class="sap-dock-body">
        <div class="plan-compare-grid">
          <div
            v-for="plan in businessPlans"
            :key="plan.idx"
            class="plan-card"
            :class="{ active: selectedSolIdx === plan.idx }"
          >
            <div class="plan-card-head">
              <span class="plan-card-title">{{ plan.title }}</span>
              <el-tag v-if="selectedSolIdx === plan.idx" type="primary" size="small" effect="plain">
                当前选用
              </el-tag>
            </div>
            <div class="plan-card-body">
              <div>
                <div class="plan-metric-label">预计全部了机</div>
                <div class="plan-metric-val">{{ minToClock(plan.sol.cmax, true) }}</div>
              </div>
              <div>
                <div class="plan-metric-label">按期交付</div>
                <div class="plan-metric-val">{{ plan.okCount }} / {{ plan.totalCount }} 单</div>
              </div>
              <div>
                <div class="plan-metric-label">预计电费</div>
                <div class="plan-metric-val">¥{{ plan.sol.estimated_cost_rmb }}</div>
              </div>
              <div>
                <div class="plan-metric-label">预计耗电</div>
                <div class="plan-metric-val">{{ plan.sol.estimated_kwh }} 度</div>
              </div>
            </div>
            <div class="plan-card-foot">
              <span>{{ plan.diffText }}</span>
              <el-button
                v-if="selectedSolIdx !== plan.idx"
                size="small"
                type="primary"
                link
                @click="selectSolution(plan.idx)"
              >
                选用此方案
              </el-button>
            </div>
          </div>
        </div>
      </div>

      <!-- Tab 2: 机台负荷与电费明细 -->
      <div v-show="dockTab === 'load'" class="sap-dock-body">
        <div v-if="activeSol.tou_breakdown" class="tou-strip">
          <div class="tou-chip-cell valley">
            <span>谷段电费</span>
            <strong>{{ activeSol.tou_breakdown.VALLEY?.kwh ?? 0 }} 度 / ¥{{ activeSol.tou_breakdown.VALLEY?.rmb ?? 0 }}</strong>
          </div>
          <div class="tou-chip-cell">
            <span>平段电费</span>
            <strong>{{ activeSol.tou_breakdown.FLAT?.kwh ?? 0 }} 度 / ¥{{ activeSol.tou_breakdown.FLAT?.rmb ?? 0 }}</strong>
          </div>
          <div class="tou-chip-cell peak">
            <span>峰段电费</span>
            <strong>{{ activeSol.tou_breakdown.PEAK?.kwh ?? 0 }} 度 / ¥{{ activeSol.tou_breakdown.PEAK?.rmb ?? 0 }}</strong>
          </div>
          <div class="tou-chip-cell sharp">
            <span>尖峰电费</span>
            <strong>{{ activeSol.tou_breakdown.SHARP?.kwh ?? 0 }} 度 / ¥{{ activeSol.tou_breakdown.SHARP?.rmb ?? 0 }}</strong>
          </div>
        </div>
        <el-row :gutter="14">
          <el-col :xs="24" :lg="11">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
              <span class="sap-meta-text">{{ loadChartMode === 'util' ? '各机台负荷率 (%)' : '逐小时车间耗电 × 分时电价' }}</span>
              <div class="sap-segmented">
                <button
                  type="button"
                  class="sap-seg-btn"
                  :class="{ active: loadChartMode === 'util' }"
                  @click="switchLoadChart('util')"
                >
                  机台负荷
                </button>
                <button
                  type="button"
                  class="sap-seg-btn"
                  :class="{ active: loadChartMode === 'hourly' }"
                  @click="switchLoadChart('hourly')"
                >
                  削峰填谷曲线
                </button>
              </div>
            </div>
            <div v-show="loadChartMode === 'util'" ref="utilChartRef" style="height: 175px; width: 100%;"></div>
            <HourlyEnergyChart v-if="loadChartMode === 'hourly'" :solution="activeSol" height="175px" />
          </el-col>
          <el-col :xs="24" :lg="13">
            <el-table
              :data="machineLoadRows"
              border
              size="small"
              max-height="175"
              highlight-current-row
              style="cursor: pointer;"
              @row-click="handleMachineRowClick"
            >
              <el-table-column prop="name" label="机台（点击定位甘特图）" min-width="150" />
              <el-table-column prop="utilText" label="负荷率" width="76" align="right" />
              <el-table-column prop="processing_time" label="加工(分)" width="82" align="right" />
              <el-table-column prop="changeover_time" label="换款(分)" width="82" align="right" />
              <el-table-column prop="idle_time" label="空转(分)" width="82" align="right" />
              <el-table-column prop="costText" label="分时电费" width="90" align="right" />
            </el-table>
          </el-col>
        </el-row>
      </div>

      <!-- Tab 3: 交期风险与异常处理 -->
      <div v-show="dockTab === 'risk'" class="sap-dock-body">
        <el-table
          v-if="riskItems.length"
          :data="riskItems"
          border
          size="small"
          max-height="200"
          style="cursor: pointer;"
          @row-click="handleRiskRowClick"
        >
          <el-table-column prop="severity" label="级别" width="80" align="center">
            <template #default="{ row }">
              <el-tag :type="row.severity === '严重' ? 'danger' : 'warning'" size="small">
                {{ row.severity }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="category" label="类型" width="110" />
          <el-table-column prop="target" label="涉及对象" width="165" />
          <el-table-column prop="message" label="情况说明" show-overflow-tooltip />
          <el-table-column label="处理" width="110" align="center">
            <template #default="{ row }">
              <el-button
                type="primary"
                link
                size="small"
                @click="row.action === 'pod' ? navigateTo('pod') : row.action === 'orders' ? navigateTo('orders') : startAutoSchedule()"
              >
                {{ row.actionLabel }}
              </el-button>
            </template>
          </el-table-column>
        </el-table>
        <div v-else class="sap-meta-text" style="padding: 18px 0; text-align: center;">
          当前无机台故障、无阻塞派工、无延误订单。
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onActivated, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import { ElMessage } from 'element-plus'
import { Download, Promotion, VideoPlay } from '@element-plus/icons-vue'
import { api } from '../api'
import {
  bumpDataVersion,
  energyToRmb,
  formatDurationHours,
  minToClock,
  navigateTo,
  refreshOverview,
  store,
} from '../store'
import GanttPanel from '../components/GanttPanel.vue'
import HourlyEnergyChart from '../components/HourlyEnergyChart.vue'

const respectLocked = ref(true)
const solving = ref(false)
const publishing = ref(false)
const exporting = ref(false)
const reassigning = ref(false)
const progressPct = ref(0)

const allOrders = ref([])
const highlightMachineId = ref(null)
const highlightOrderCode = ref('')

const historyRuns = ref([])
const selectedRunId = ref('')
const activeRun = ref(null)
const selectedSolIdx = ref(0)
const dockTab = ref('plans')
const loadChartMode = ref('util')

const utilChartRef = ref(null)
let utilChart = null
let pollTimer = null

const activeSol = computed(() => {
  const sols = activeRun.value?.solutions || []
  if (!sols.length) return null
  return sols[Math.min(selectedSolIdx.value, sols.length - 1)]
})

const isCurrentPublished = computed(
  () => Boolean(activeRun.value?.is_published && activeRun.value?.selected_idx === selectedSolIdx.value)
)

const onTimeStats = computed(() => {
  const orders = activeSol.value?.order_stats || []
  const ok = orders.filter((o) => o.on_time).length
  return { ok, total: orders.length, late: Math.max(0, orders.length - ok) }
})

const changeoverCount = computed(() => (activeSol.value?.changeover_events || []).length)

const bottleneckLabel = computed(() => {
  const ms = activeSol.value?.machine_stats || []
  const b = ms.find((m) => m.is_bottleneck)
  if (!b) return '负荷均衡'
  return `瓶颈：${b.name}（${b.utilization_pct}%）`
})

const businessPlans = computed(() => {
  const sols = activeRun.value?.solutions || []
  if (!sols.length) return []
  const fastIdx = 0
  const ecoIdx = sols.length - 1
  let balIdx = sols.findIndex((s) => s.strategy_role === '均衡折衷')
  if (balIdx < 0) balIdx = Math.floor(sols.length / 2)

  const fastSol = sols[fastIdx]
  const raw = [
    { idx: fastIdx, shortLabel: '保交期', title: '保交期优先' },
    { idx: balIdx, shortLabel: '均衡', title: '交期电费均衡' },
    { idx: ecoIdx, shortLabel: '省电', title: '省电降本优先' },
  ]
  const seen = new Set()
  return raw
    .filter((item) => {
      if (seen.has(item.idx)) return false
      seen.add(item.idx)
      return true
    })
    .map((item) => {
      const s = sols[item.idx]
      const orders = s.order_stats || []
      const okCount = orders.filter((o) => o.on_time).length
      const savedRmb = Number((fastSol.estimated_cost_rmb - s.estimated_cost_rmb).toFixed(1))
      const extraMin = Math.round(s.cmax - fastSol.cmax)
      let diffText = '最快全部了机'
      if (item.idx !== fastIdx) {
        if (savedRmb > 0) {
          diffText = `较保交期省 ¥${savedRmb}，晚 ${formatDurationHours(extraMin)}`
        } else {
          diffText = `与保交期接近`
        }
      }
      return { ...item, sol: s, okCount, totalCount: orders.length, diffText }
    })
})

const currentPlanLabel = computed(() => {
  const hit = businessPlans.value.find((p) => p.idx === selectedSolIdx.value)
  return hit ? hit.title : `备选方案 #${selectedSolIdx.value + 1}`
})

const touSummaryText = computed(() => {
  const s = activeSol.value
  if (!s) return ''
  if (s.tou_enabled && s.tou_breakdown) {
    const v = s.tou_breakdown.VALLEY?.kwh ?? 0
    const p = Number(((s.tou_breakdown.PEAK?.kwh ?? 0) + (s.tou_breakdown.SHARP?.kwh ?? 0)).toFixed(1))
    return `分时计费 · 谷 ${v} / 峰 ${p} 度`
  }
  return `约 ${s.estimated_kwh} 度电`
})

const machineLoadRows = computed(() =>
  (activeSol.value?.machine_stats || []).map((m) => ({
    ...m,
    utilText: m.status === 'FAULT' ? '故障' : `${m.utilization_pct}%`,
    costText: `¥${m.tou_cost_rmb !== undefined ? m.tou_cost_rmb : energyToRmb((m.processing_energy || 0) + (m.idle_energy || 0))}`,
  }))
)

const riskItems = computed(() => {
  const rows = []
  const alerts = store.alerts || {}
  for (const fm of alerts.fault_machines || []) {
    rows.push({
      severity: '严重',
      category: '机台故障',
      target: `${fm.code} ${fm.name}`,
      machineId: Number(fm.machine_id),
      message: fm.note || '机台停机，待执行派工已暂停',
      action: 'pod',
      actionLabel: '去工位处理',
    })
  }
  if ((alerts.blocked_tasks_count || 0) > 0) {
    rows.push({
      severity: '严重',
      category: '派工受阻',
      target: `${alerts.blocked_tasks_count} 道工序`,
      message: '受故障机台影响无法开工，建议重排绕开',
      action: 'reschedule',
      actionLabel: '重新排产',
    })
  }
  for (const so of alerts.shortage_orders || []) {
    rows.push({
      severity: '警告',
      category: '物料缺料',
      target: so.order_code,
      message: so.material_note || '物料未齐套，已拦截开工并跳过排产',
      action: 'orders',
      actionLabel: '去补料齐套',
    })
  }
  if ((alerts.rush_unscheduled_count || 0) > 0) {
    rows.push({
      severity: '警告',
      category: '待排急单',
      target: `${alerts.rush_unscheduled_count} 张工单`,
      message: '存在新插入的加急工单尚未排入计划',
      action: 'reschedule',
      actionLabel: '重新排产',
    })
  } else if ((alerts.unscheduled_count || 0) > 0) {
    rows.push({
      severity: '警告',
      category: '待排工单',
      target: `${alerts.unscheduled_count} 张工单`,
      message: '存在新录入工单尚未排入计划',
      action: 'orders',
      actionLabel: '查看工单',
    })
  }
  for (const o of activeSol.value?.order_stats || []) {
    if (!o.on_time) {
      rows.push({
        severity: '警告',
        category: '交期延误',
        target: o.order_code,
        orderCode: o.order_code,
        message: `预计 ${minToClock(o.completion_time, true)} 完工，晚于交期 ${minToClock(o.due_date, true)}`,
        action: 'orders',
        actionLabel: '调整交期',
      })
    }
  }
  return rows
})

function renderUtilChart() {
  if (!utilChartRef.value || !activeSol.value) return
  if (!utilChart) utilChart = echarts.init(utilChartRef.value)
  const ms = activeSol.value.machine_stats || []
  utilChart.setOption({
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#1d2d3e',
      borderWidth: 0,
      textStyle: { color: '#fff', fontSize: 12 },
      formatter: (p) => `${p[0].name} 负荷率：${p[0].value}%`,
    },
    grid: { left: 46, right: 14, top: 22, bottom: 26 },
    xAxis: {
      type: 'category',
      data: ms.map((m) => `M${m.machine_id}`),
      axisLine: { lineStyle: { color: '#d9e0e6' } },
      axisLabel: { color: '#556b82', fontSize: 12 },
    },
    yAxis: {
      type: 'value',
      max: 100,
      axisLabel: { formatter: '{value}%', color: '#556b82', fontSize: 12 },
      splitLine: { lineStyle: { type: 'dashed', color: '#eaecef' } },
    },
    series: [
      {
        type: 'bar',
        barMaxWidth: 30,
        label: { show: true, position: 'top', formatter: '{c}%', fontSize: 12, color: '#1d2d3e' },
        data: ms.map((m) => ({
          value: m.status === 'FAULT' ? 0 : m.utilization_pct,
          itemStyle: {
            color: m.status === 'FAULT' ? '#aa0808' : m.is_bottleneck ? '#b45309' : '#0070f2',
          },
        })),
      },
    ],
  })
}

async function switchLoadChart(mode) {
  loadChartMode.value = mode
  if (mode === 'util') {
    await nextTick()
    renderUtilChart()
    utilChart?.resize()
  }
}

async function switchDockTab(tab) {
  dockTab.value = tab
  await nextTick()
  if (tab === 'load') {
    renderUtilChart()
    utilChart?.resize()
  }
}

async function selectSolution(idx) {
  selectedSolIdx.value = idx
  if (dockTab.value === 'load') {
    await nextTick()
    renderUtilChart()
  }
}

async function loadHistory(autoSelect = false) {
  const res = await api.listSchedules(20)
  historyRuns.value = res.runs
  if (autoSelect && !activeRun.value && res.runs.length) {
    const pick =
      res.runs.find((r) => r.is_published && r.status === 'DONE') ||
      res.runs.find((r) => r.status === 'DONE')
    if (pick) await loadRunDetail(pick.run_id)
  }
}

async function loadRunDetail(runId) {
  const run = await api.getSchedule(runId)
  activeRun.value = run
  selectedRunId.value = run.run_id
  selectedSolIdx.value = run.selected_idx || 0
  if (dockTab.value === 'load') {
    await nextTick()
    renderUtilChart()
  }
}

async function handleSelectHistory(runId) {
  if (!runId) return
  try {
    await loadRunDetail(runId)
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function startAutoSchedule() {
  if (solving.value) return
  solving.value = true
  progressPct.value = 5
  try {
    const res = await api.runSchedule({
      algorithm: 'ILMPEA',
      budget_sec: 6,
      seed: 42,
      respect_locked: respectLocked.value,
      trigger_reason: '车间排产计划一键生成',
    })
    pollProgress(res.run_id)
  } catch (e) {
    solving.value = false
    ElMessage.error(e.message)
  }
}

function pollProgress(runId) {
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = setInterval(async () => {
    try {
      const run = await api.getSchedule(runId)
      progressPct.value = run.progress_pct
      if (run.status === 'DONE') {
        clearInterval(pollTimer)
        pollTimer = null
        solving.value = false
        activeRun.value = run
        selectedRunId.value = run.run_id
        selectedSolIdx.value = run.selected_idx || 0
        await loadHistory(false)
        ElMessage.success('排产计划已生成，可对比三套方案后下发车间')
      } else if (run.status === 'FAILED') {
        clearInterval(pollTimer)
        pollTimer = null
        solving.value = false
        ElMessage.error(`排产失败：${run.message}`)
      }
    } catch (e) {
      clearInterval(pollTimer)
      pollTimer = null
      solving.value = false
      ElMessage.error(e.message)
    }
  }, 450)
}

async function handlePublish() {
  if (!activeRun.value) return
  publishing.value = true
  try {
    const res = await api.publishSchedule(activeRun.value.run_id, selectedSolIdx.value)
    ElMessage.success(`已下发派工：机台 ${res.machine_tasks_created} 条、AGV ${res.agv_tasks_created} 条`)
    await Promise.all([loadRunDetail(activeRun.value.run_id), loadHistory(false), refreshOverview()])
    bumpDataVersion()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    publishing.value = false
  }
}

async function handleExportGantt() {
  if (!activeRun.value) return
  exporting.value = true
  try {
    await api.exportGantt300Dpi({ run_id: activeRun.value.run_id, solution_idx: selectedSolIdx.value })
    ElMessage.success('已导出高清甘特图')
    bumpDataVersion()
    navigateTo('reports')
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    exporting.value = false
  }
}

watch(
  () => store.requestedDockTab,
  async (tab) => {
    if (tab && ['plans', 'load', 'risk'].includes(tab)) {
      dockTab.value = tab
      store.requestedDockTab = ''
      await nextTick()
      if (tab === 'load') {
        renderUtilChart()
        utilChart?.resize()
      }
    }
  },
  { immediate: true }
)

async function loadOrders() {
  try {
    allOrders.value = (await api.listOrders()).orders || []
  } catch {
    allOrders.value = []
  }
}

function handleMachineRowClick(row) {
  highlightOrderCode.value = ''
  highlightMachineId.value = Number(row.machine_id)
}

function handleRiskRowClick(row) {
  if (row.machineId) {
    highlightOrderCode.value = ''
    highlightMachineId.value = Number(row.machineId)
  } else if (row.orderCode) {
    highlightMachineId.value = null
    highlightOrderCode.value = row.orderCode
  }
}

function clearHighlight() {
  highlightMachineId.value = null
  highlightOrderCode.value = ''
}

async function handleReassign(payload) {
  if (!activeRun.value) return
  reassigning.value = true
  try {
    const res = await api.reassignScheduleOp(activeRun.value.run_id, {
      solution_idx: selectedSolIdx.value,
      ...payload,
    })
    if (activeRun.value.solutions && res.solution) {
      activeRun.value.solutions[res.solution_idx] = res.solution
    }
    await refreshOverview()
    bumpDataVersion()
    const baseMsg = `已调整 ${payload.order_code}-OP${payload.op_index} 至 M${payload.target_machine_id}`
    ElMessage.success(res.agv_notice ? `${baseMsg}（${res.agv_notice}）` : baseMsg)
    if (dockTab.value === 'load') {
      await nextTick()
      renderUtilChart()
    }
  } catch (e) {
    ElMessage.error(`改派被拦截：${e.message}`)
  } finally {
    reassigning.value = false
  }
}

watch(() => store.dataVersion, () => { loadHistory(false); loadOrders() })

onMounted(async () => {
  await Promise.all([refreshOverview(), loadHistory(true), loadOrders()])
  window.addEventListener('resize', () => utilChart?.resize())
})

onActivated(async () => {
  await Promise.all([loadHistory(false), loadOrders()])
  await nextTick()
  if (dockTab.value === 'load') utilChart?.resize()
})

onBeforeUnmount(() => {
  if (pollTimer) clearInterval(pollTimer)
  utilChart?.dispose()
})
</script>
