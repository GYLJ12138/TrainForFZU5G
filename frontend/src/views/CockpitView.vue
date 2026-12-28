<template>
  <div style="display: flex; flex-direction: column; gap: 14px;">
    <!-- 分组 1：快捷业务入口与排产状态（吸收 FrePPLe 舒展分层布局） -->
    <div>
      <div class="cockpit-section-title">车间运营总览</div>
      <div class="sap-summary-bar">
      <div class="sap-summary-cell cockpit-kpi-click" @click="navigateTo('orders')">
        <div class="sap-summary-label">订单按期交付</div>
        <div class="sap-summary-value" :class="{ warn: orderDelivery.late > 0 }">
          {{ orderDelivery.total ? `${orderDelivery.ok} / ${orderDelivery.total} 单` : '--' }}
        </div>
        <div class="sap-summary-sub">
          {{ orderDelivery.late > 0 ? `${orderDelivery.late} 单延误风险 · 预计了机 ${finishClock}` : `预计全部了机 ${finishClock}` }}
        </div>
      </div>

      <div class="sap-summary-cell cockpit-kpi-click" @click="navigateTo('resources')">
        <div class="sap-summary-label">设备在线与瓶颈负荷</div>
        <div class="sap-summary-value" :class="{ danger: (ov?.machine_counts?.fault || 0) > 0 }">
          在线 {{ ov?.machine_counts?.online ?? 0 }} / {{ ov?.machine_counts?.total ?? 0 }} 台
        </div>
        <div class="sap-summary-sub">
          {{ bottleneckSummary }}
        </div>
      </div>

      <div class="sap-summary-cell cockpit-kpi-click" @click="navigateTo('sequencer', 'load')">
        <div class="sap-summary-label">当班分时电费与耗电</div>
        <div class="sap-summary-value">
          {{ activeSol ? `¥${activeSol.estimated_cost_rmb}` : '--' }}
        </div>
        <div class="sap-summary-sub">
          {{ energyDeltaText }}
        </div>
      </div>

      <div class="sap-summary-cell cockpit-kpi-click" @click="navigateTo('reports')">
        <div class="sap-summary-label">现场完工进度与良率</div>
        <div class="sap-summary-value">
          {{ dispatchProgressPct }}%{{ yieldText ? ` · 良率 ${yieldText}` : '' }}
        </div>
        <div class="sap-summary-sub">
          机台派工 {{ ov?.dispatch_counts?.machine_done ?? 0 }}/{{ ov?.dispatch_counts?.machine_total ?? 0 }} · 实产 {{ ov?.yield_summary?.total_actual_meters ?? 0 }}m
        </div>
      </div>
    </div>
    </div>

    <!-- 分组 2：负荷与交付分析 -->
    <div>
      <div class="cockpit-section-title">负荷与交付分析</div>
      <el-row :gutter="12">
      <el-col :xs="24" :lg="13">
        <div class="sap-section">
          <div class="sap-section-header">
            <div>
              <h2 class="sap-title">当班逐小时车间负荷 × 峰谷分时电价（削峰填谷分析）</h2>
            </div>
            <el-button size="small" link type="primary" @click="navigateTo('sequencer', 'load')">
              查看排产甘特图
            </el-button>
          </div>
          <div class="sap-section-pad" style="border: none;">
            <HourlyEnergyChart v-if="activeSol" :solution="activeSol" height="245px" />
            <div v-else class="sap-meta-text" style="padding: 80px 0; text-align: center;">
              当前尚未发布排产计划，请先在「排产计划」一键生成并下发。
            </div>
          </div>
        </div>
      </el-col>

      <el-col :xs="24" :lg="11">
        <div class="sap-section">
          <div class="sap-section-header">
            <h2 class="sap-title">订单交付周期构成（加工 vs 等待搬运）</h2>
            <el-button size="small" link type="primary" @click="navigateTo('orders')">
              管理工单
            </el-button>
          </div>
          <div class="sap-section-pad" style="border: none;">
            <div v-if="activeSol?.order_stats?.length" ref="orderChartRef" style="width: 100%; height: 245px;"></div>
            <div v-else class="sap-meta-text" style="padding: 80px 0; text-align: center;">
              暂无已发布订单排程数据。
            </div>
          </div>
        </div>
      </el-col>
    </el-row>
    </div>

    <!-- 分组 3：执行状态与异常诊断 -->
    <div>
      <div class="cockpit-section-title">执行状态与异常诊断</div>
      <el-row :gutter="12">
      <el-col :xs="24" :lg="13">
        <div class="sap-section">
          <div class="sap-section-header">
            <h2 class="sap-title">车间异常与排程风险诊断（{{ diagnosticItems.length }}）</h2>
            <el-button size="small" type="primary" link @click="navigateTo('sequencer', 'risk')">
              进入排产处理
            </el-button>
          </div>
          <div class="sap-section-pad" style="border: none;">
            <el-table
              v-if="diagnosticItems.length"
              :data="diagnosticItems"
              border
              size="small"
              max-height="220"
            >
              <el-table-column prop="severity" label="级别" width="72" align="center">
                <template #default="{ row }">
                  <el-tag :type="row.severity === '严重' ? 'danger' : 'warning'" size="small" effect="plain">
                    {{ row.severity }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="category" label="类型" width="95" />
              <el-table-column prop="target" label="对象" width="135" show-overflow-tooltip />
              <el-table-column prop="detail" label="说明" show-overflow-tooltip />
              <el-table-column label="操作" width="84" align="center">
                <template #default="{ row }">
                  <el-button type="primary" link size="small" @click="row.go()">
                    {{ row.actionLabel }}
                  </el-button>
                </template>
              </el-table-column>
            </el-table>
            <div v-else class="sap-meta-text" style="padding: 28px 0; text-align: center;">
              当前运行正常：无机台故障、无缺料阻塞、无延期订单。
            </div>
          </div>
        </div>
      </el-col>

      <el-col :xs="24" :lg="11">
        <div class="sap-section">
          <div class="sap-section-header">
            <h2 class="sap-title">机台实时状态与负荷</h2>
            <el-button size="small" link type="primary" @click="navigateTo('pod')">
              进入车间工位
            </el-button>
          </div>
          <div class="sap-section-pad" style="border: none;">
            <div class="cockpit-machine-grid">
              <div
                v-for="m in machineCards"
                :key="m.machine_id"
                class="cockpit-m-card"
                :class="{ 'is-fault': m.status === 'FAULT', 'is-bn': m.isBottleneck }"
                @click="navigateTo('pod')"
              >
                <div class="cockpit-m-top">
                  <span style="display:inline-flex;align-items:center;gap:4px;font-weight:600;">
                    <MesIcon name="loom" :size="13" :class="m.status === 'FAULT' ? 'icon-danger' : 'icon-muted'" />
                    {{ m.code }}
                  </span>
                  <el-tag
                    :type="m.status === 'FAULT' ? 'danger' : m.isBottleneck ? 'warning' : 'success'"
                    size="small"
                    effect="plain"
                  >
                    {{ m.status === 'FAULT' ? '故障' : m.isBottleneck ? '瓶颈' : '在线' }}
                  </el-tag>
                </div>
                <div class="sap-meta-text" style="margin-top: 3px;">{{ m.machine_type }} · 负荷 {{ m.utilPct }}%</div>
              </div>
            </div>
          </div>
        </div>
      </el-col>
    </el-row>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onActivated, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import { minToClock, navigateTo, refreshOverview, store } from '../store'
import HourlyEnergyChart from '../components/HourlyEnergyChart.vue'
import MesIcon from '../components/MesIcon.vue'

const orderChartRef = ref(null)
let orderChart = null

const ov = computed(() => store.overview)
const activeSol = computed(() => ov.value?.published_run?.active_solution || null)

const finishClock = computed(() =>
  activeSol.value ? minToClock(activeSol.value.cmax, true) : '--'
)

const orderDelivery = computed(() => {
  const list = activeSol.value?.order_stats || []
  const ok = list.filter((o) => o.on_time).length
  return { total: list.length, ok, late: list.length - ok }
})

const bottleneckSummary = computed(() => {
  const ms = activeSol.value?.machine_stats || []
  if (!ms.length) return '尚未生成机台负荷'
  const bn = ms.find((m) => m.is_bottleneck) || [...ms].sort((a, b) => b.utilization_pct - a.utilization_pct)[0]
  return `瓶颈 ${bn.name}（负荷 ${bn.utilization_pct}%）`
})

const energyDeltaText = computed(() => {
  const sol = activeSol.value
  if (!sol) return '等待排产估算'
  const kwh = sol.estimated_kwh ?? 0
  if (sol.tou_enabled && sol.flat_cost_rmb) {
    const diff = Number((sol.flat_cost_rmb - sol.tou_cost_rmb).toFixed(1))
    if (diff > 0) return `耗电 ${kwh} 度 · 较均价省 ¥${diff}`
    if (diff < 0) return `耗电 ${kwh} 度 · 峰段多 ¥${Math.abs(diff)}`
  }
  return `预计总耗电 ${kwh} 度`
})

const dispatchProgressPct = computed(() => {
  const dc = ov.value?.dispatch_counts
  if (!dc || !dc.machine_total) return 0
  return Math.round((dc.machine_done / dc.machine_total) * 100)
})

const yieldText = computed(() => {
  const rate = ov.value?.yield_summary?.yield_rate_pct
  return rate !== null && rate !== undefined ? `${rate}%` : ''
})

const machineCards = computed(() => {
  const msById = new Map((activeSol.value?.machine_stats || []).map((m) => [Number(m.machine_id), m]))
  return (ov.value?.machines || []).map((m) => {
    const stat = msById.get(Number(m.machine_id))
    return {
      ...m,
      utilPct: stat ? stat.utilization_pct : 0,
      isBottleneck: Boolean(stat?.is_bottleneck) && m.status !== 'FAULT',
    }
  })
})

const diagnosticItems = computed(() => {
  const items = []
  for (const fm of store.alerts.fault_machines || []) {
    items.push({
      severity: '严重',
      category: '设备故障',
      target: fm.name,
      detail: fm.note || '设备故障停机，请前往工位修复或滚动重排',
      actionLabel: '去修复',
      go: () => navigateTo('pod'),
    })
  }
  for (const so of store.alerts.shortage_orders || []) {
    items.push({
      severity: '严重',
      category: '物料缺料',
      target: so.order_code,
      detail: so.material_note || '物料未齐套，已自动拦截排产与开工',
      actionLabel: '查齐套',
      go: () => navigateTo('orders'),
    })
  }
  for (const o of activeSol.value?.order_stats || []) {
    if (!o.on_time) {
      items.push({
        severity: '预警',
        category: '交期延误',
        target: o.order_code,
        detail: `预计 ${minToClock(o.completion_time)} 完工，晚于交期 ${Math.round(o.delay || 0)} 分钟`,
        actionLabel: '调排程',
        go: () => navigateTo('sequencer'),
      })
    }
  }
  if ((store.alerts.unscheduled_count || 0) > 0) {
    items.push({
      severity: '预警',
      category: '待排工单',
      target: `${store.alerts.unscheduled_count} 张工单`,
      detail: '存在新录入或紧急插单尚未排入当前计划',
      actionLabel: '去排产',
      go: () => navigateTo('sequencer'),
    })
  }
  return items
})

function renderOrderChart() {
  if (!orderChartRef.value) return
  if (!orderChart) orderChart = echarts.init(orderChartRef.value)
  const list = [...(activeSol.value?.order_stats || [])].slice(0, 12)
  if (!list.length) {
    orderChart.clear()
    return
  }
  orderChart.setOption({
    animation: false,
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
    },
    legend: {
      top: 0,
      left: 'center',
      itemWidth: 10,
      itemHeight: 10,
      textStyle: { fontSize: 12, color: '#556b82' },
    },
    grid: { left: 68, right: 38, top: 34, bottom: 26 },
    xAxis: {
      type: 'value',
      name: '分钟',
      nameGap: 6,
      nameTextStyle: { fontSize: 11, color: '#556b82' },
      axisLabel: { fontSize: 11, color: '#556b82' },
      splitLine: { lineStyle: { color: '#edf1f5' } },
    },
    yAxis: {
      type: 'category',
      inverse: true,
      data: list.map((o) => {
        const parts = String(o.order_code || '').split('-')
        return parts.length > 1 ? parts[parts.length - 1] : o.order_code
      }),
      axisLabel: { fontSize: 11, color: '#1d2d3e' },
      axisLine: { lineStyle: { color: '#d9e0e6' } },
    },
    series: [
      {
        name: '有效加工',
        type: 'bar',
        stack: 'span',
        barMaxWidth: 14,
        itemStyle: { color: '#1b6ec2' },
        data: list.map((o) => Math.round(o.processing_time || 0)),
      },
      {
        name: '等待与搬运',
        type: 'bar',
        stack: 'span',
        barMaxWidth: 14,
        itemStyle: { color: '#c5d2e0' },
        data: list.map((o) => Math.round(o.wait_and_transit_time || 0)),
      },
    ],
  })
}

function handleResize() {
  orderChart?.resize()
}

watch(activeSol, async () => {
  await nextTick()
  renderOrderChart()
})

watch(() => store.dataVersion, async () => {
  await refreshOverview()
  await nextTick()
  renderOrderChart()
})

onMounted(async () => {
  await refreshOverview()
  await nextTick()
  renderOrderChart()
  window.addEventListener('resize', handleResize)
})

onActivated(async () => {
  await nextTick()
  orderChart?.resize()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
  orderChart?.dispose()
})
</script>
