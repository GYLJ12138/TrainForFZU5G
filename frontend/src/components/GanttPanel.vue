<template>
  <div class="sap-section">
    <div class="sap-section-header">
      <div style="display: flex; align-items: center; gap: 12px; flex-wrap: wrap;">
        <h2 class="sap-title">车间排产甘特图</h2>
        <div class="sap-segmented">
          <button
            type="button"
            class="sap-seg-btn"
            :class="{ active: viewMode === 'machine' }"
            @click="switchMode('machine')"
          >
            按机台与 AGV
          </button>
          <button
            type="button"
            class="sap-seg-btn"
            :class="{ active: viewMode === 'order' }"
            @click="switchMode('order')"
          >
            按生产工单
          </button>
        </div>

        <div class="sap-segmented">
          <button
            v-for="z in ZOOM_OPTIONS"
            :key="z.value"
            type="button"
            class="sap-seg-btn"
            :class="{ active: zoomLevel === z.value }"
            @click="setZoom(z.value)"
          >
            {{ z.label }}
          </button>
        </div>

        <el-button-group size="small">
          <el-button @click="expandAll">展开</el-button>
          <el-button @click="collapseAll">折叠</el-button>
        </el-button-group>
      </div>

      <div class="gantt-legend">
        <span><i class="lg-box" style="background:#fff;border:1.5px solid #aa0808;"></i>关键路径</span>
        <span><i class="lg-box" style="background:#e0a458;border:1px solid #b45309;"></i>换型</span>
        <span><i class="lg-box" style="background:#6c7a89;border:1px dashed #1d2d3e;"></i>锁定</span>
        <span><i class="lg-box" style="background:#eaf2fb;border:1px dashed #4a7ebb;"></i>AGV 空驶</span>
      </div>
    </div>

    <div ref="ganttContainer" class="gantt-host" :style="{ height }"></div>

    <el-drawer v-model="detailOpen" :title="selectedTask?.detailTitle || '任务详情'" size="360px">
      <el-descriptions v-if="selectedTask" :column="1" border size="small">
        <el-descriptions-item label="类型">{{ selectedTask.kindLabel }}</el-descriptions-item>
        <el-descriptions-item label="工单">{{ selectedTask.orderCode || '-' }}</el-descriptions-item>
        <el-descriptions-item label="内容">{{ selectedTask.text }}</el-descriptions-item>
        <el-descriptions-item label="资源">{{ selectedTask.resourceName }}</el-descriptions-item>
        <el-descriptions-item label="计划时段">{{ selectedTask.clockRange }}</el-descriptions-item>
        <el-descriptions-item label="持续时长">{{ selectedTask.tDur }} 分钟</el-descriptions-item>
        <el-descriptions-item v-if="selectedTask.kwh !== undefined" label="估算耗电">
          {{ selectedTask.kwh }} 度
        </el-descriptions-item>
        <el-descriptions-item label="关键路径">{{ selectedTask.isCritical ? '是' : '否' }}</el-descriptions-item>
        <el-descriptions-item v-if="selectedTask.isFrozen" label="状态">已锁定</el-descriptions-item>
      </el-descriptions>
    </el-drawer>
  </div>
</template>

<script setup>
import { nextTick, onActivated, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { gantt } from 'dhtmlx-gantt'
import { ORDER_PALETTE, energyToKwh, minToClock } from '../store'

const props = defineProps({
  solution: { type: Object, default: null },
  height: { type: String, default: '360px' },
})

const ZOOM_OPTIONS = [
  { value: '15m', label: '15分' },
  { value: '30m', label: '30分' },
  { value: '1h', label: '1小时' },
  { value: '2h', label: '2小时' },
]

const ganttContainer = ref(null)
const viewMode = ref('machine')
const zoomLevel = ref('1h')
const detailOpen = ref(false)
const selectedTask = ref(null)

const BASE_MS = new Date(2026, 0, 1, 8, 0, 0).getTime()
const minToDate = (m) => new Date(BASE_MS + Math.max(0, Number(m || 0)) * 60000)

let eventIds = []
let initialized = false

function buildScaleConfig(level) {
  if (level === '15m') {
    gantt.config.scales = [
      { unit: 'hour', step: 1, format: '%H:%i' },
      { unit: 'minute', step: 15, format: '%i' },
    ]
    gantt.config.min_column_width = 40
  } else if (level === '30m') {
    gantt.config.scales = [
      { unit: 'hour', step: 1, format: '%H:%i' },
      { unit: 'minute', step: 30, format: '%i' },
    ]
    gantt.config.min_column_width = 44
  } else if (level === '1h') {
    gantt.config.scales = [{ unit: 'hour', step: 1, format: '%H:%i' }]
    gantt.config.min_column_width = 60
  } else {
    gantt.config.scales = [{ unit: 'hour', step: 2, format: '%H:%i' }]
    gantt.config.min_column_width = 68
  }
}

function initGantt() {
  if (initialized || !ganttContainer.value) return
  gantt.plugins({ tooltip: true })
  gantt.config.readonly = true
  gantt.config.drag_move = false
  gantt.config.drag_resize = false
  gantt.config.drag_progress = false
  gantt.config.drag_links = false
  gantt.config.row_height = 28
  gantt.config.bar_height = 20
  gantt.config.scale_height = 38
  gantt.config.show_progress = false
  gantt.config.fit_tasks = false
  gantt.config.duration_unit = 'minute'
  gantt.config.grid_resize = true
  gantt.config.grid_width = 365
  gantt.config.keep_grid_width = true
  gantt.config.autofit = false
  gantt.config.columns = [
    { name: 'text', label: '资源 / 工序 / 指令', width: 225, min_width: 210, tree: true },
    { name: 'meta', label: '状态', width: 78, min_width: 72, align: 'center' },
    { name: 'tDur', label: '时长', width: 62, min_width: 58, align: 'center' },
  ]
  gantt.config.layout = {
    css: 'gantt_container',
    cols: [
      {
        width: 365,
        min_width: 320,
        rows: [
          { view: 'grid', scrollX: 'gridScroll', scrollable: true, scrollY: 'scrollVer' },
          { view: 'scrollbar', id: 'gridScroll', group: 'horizontal' },
        ],
      },
      { resizer: true, width: 1 },
      {
        rows: [
          { view: 'timeline', scrollX: 'scrollHor', scrollY: 'scrollVer' },
          { view: 'scrollbar', id: 'scrollHor', group: 'horizontal' },
        ],
      },
      { view: 'scrollbar', id: 'scrollVer' },
    ],
  }
  buildScaleConfig(zoomLevel.value)

  gantt.templates.task_class = (_s, _e, task) => {
    if (task.isRowParent) return 'mes-resource-row'
    if (task.kind === 'changeover') return 'mes-op-changeover'
    if (task.kind === 'agv_empty') return 'mes-agv-empty'
    if (task.kind === 'agv_loaded') return 'mes-agv-loaded'
    if (task.isFrozen) return 'mes-op-frozen'
    if (task.isCritical) return 'mes-op-critical'
    return 'mes-op-normal'
  }

  gantt.templates.grid_row_class = (_s, _e, task) => {
    if (!task.isRowParent) return ''
    if (task.rowStatus === 'FAULT') return 'mes-row-fault'
    if (task.isBottleneck) return 'mes-row-bottleneck'
    return 'mes-row-parent'
  }
  gantt.templates.task_row_class = (_s, _e, task) => {
    if (!task.isRowParent) return ''
    if (task.rowStatus === 'FAULT') return 'mes-row-fault'
    if (task.isBottleneck) return 'mes-row-bottleneck'
    return 'mes-row-parent'
  }

  gantt.templates.tooltip_text = (_s, _e, task) => {
    if (task.isRowParent) return `<strong>${task.text}</strong>`
    return [
      `<strong>${task.detailTitle || task.text}</strong>`,
      task.orderCode ? `工单：${task.orderCode}` : '',
      `资源：${task.resourceName || '-'}`,
      `时段：${task.clockRange}（${task.tDur} 分钟）`,
      task.kwh !== undefined ? `估算耗电：${task.kwh} 度` : '',
      task.isCritical ? '关键路径工序' : '',
      task.isFrozen ? '已锁定' : '',
    ]
      .filter(Boolean)
      .join('<br/>')
  }

  gantt.init(ganttContainer.value)

  eventIds.push(
    gantt.attachEvent('onTaskClick', (id) => {
      const task = gantt.getTask(id)
      if (task && !task.isRowParent) {
        selectedTask.value = task
        detailOpen.value = true
      }
      return true
    })
  )
  initialized = true
}

function buildDataset(sol) {
  const data = []
  const links = []
  if (!sol) return { data, links }
  const cmax = Math.max(30, Number(sol.cmax || 30))
  let seq = 1

  if (viewMode.value === 'machine') {
    for (const m of sol.machine_stats || []) {
      const pid = `M_${m.machine_id}`
      data.push({
        id: pid,
        text: m.name,
        meta: m.status === 'FAULT' ? '故障' : m.is_bottleneck ? '瓶颈' : `${m.utilization_pct}%`,
        tDur: m.processing_time ? `${m.processing_time}` : '-',
        start_date: minToDate(0),
        end_date: minToDate(cmax),
        open: true,
        isRowParent: true,
        isBottleneck: m.is_bottleneck,
        rowStatus: m.status,
      })

      const children = []
      for (const co of (sol.changeover_events || []).filter((c) => c.machine_id === m.machine_id)) {
        children.push({
          id: `CO_${seq++}`,
          parent: pid,
          text: '异款换型',
          meta: '换型',
          tDur: `${co.duration}`,
          start_date: minToDate(co.start_time),
          end_date: minToDate(Math.max(co.end_time, co.start_time + 1)),
          kind: 'changeover',
          detailTitle: `换型 M${m.machine_id}`,
          kindLabel: '换型停台',
          orderCode: `${co.from_style} -> ${co.to_style}`,
          resourceName: m.name,
          tStart: co.start_time,
          tEnd: co.end_time,
          clockRange: `${minToClock(co.start_time)} ~ ${minToClock(co.end_time)}`,
        })
      }
      for (const ev of (sol.op_events || []).filter((e) => e.machine_id === m.machine_id)) {
        const col = ev.is_frozen
          ? '#6c7a89'
          : ORDER_PALETTE[(Number(ev.job_id) - 1) % ORDER_PALETTE.length]
        children.push({
          id: `OP_${ev.order_code}_${ev.op_index}`,
          parent: pid,
          text: `J${ev.job_id}-${ev.op_index} ${ev.stage_name}`,
          meta: ev.is_frozen ? '锁定' : ev.is_critical ? '关键' : `AGV${ev.agv_id || 0}`,
          tDur: `${ev.processing_time}`,
          start_date: minToDate(ev.start_time),
          end_date: minToDate(Math.max(ev.end_time, ev.start_time + 1)),
          color: col,
          kind: 'op',
          detailTitle: `${ev.order_code} OP${ev.op_index}（${ev.stage_name}）`,
          kindLabel: '加工工序',
          orderCode: ev.order_code,
          resourceName: `${m.name}（${ev.agv_id ? 'AGV' + ev.agv_id : '同机免运'}）`,
          tStart: ev.start_time,
          tEnd: ev.end_time,
          clockRange: `${minToClock(ev.start_time)} ~ ${minToClock(ev.end_time)}`,
          kwh: energyToKwh(ev.processing_energy),
          isCritical: Boolean(ev.is_critical),
          isFrozen: Boolean(ev.is_frozen),
        })
      }
      children.sort((a, b) => a.tStart - b.tStart)
      data.push(...children)
    }

    for (const a of sol.agv_stats || []) {
      const pid = `A_${a.agv_id}`
      data.push({
        id: pid,
        text: a.name,
        meta: `${a.trips}趟`,
        tDur: `${a.loaded_time}`,
        start_date: minToDate(0),
        end_date: minToDate(cmax),
        open: true,
        isRowParent: true,
      })

      const agvChildren = []
      for (const leg of (sol.agv_events || []).filter((g) => g.agv_id === a.agv_id)) {
        const isLoad = leg.leg_type === 'loaded'
        const fromTxt = leg.from_loc === 0 ? 'LU' : `M${leg.from_loc}`
        const toTxt = leg.to_loc === 0 ? 'LU' : `M${leg.to_loc}`
        agvChildren.push({
          id: `LEG_${seq++}`,
          parent: pid,
          text: isLoad ? `重载 J${leg.job_id}-${leg.op_index}` : '空驶',
          meta: `${fromTxt}->${toTxt}`,
          tDur: `${leg.duration}`,
          start_date: minToDate(leg.start_time),
          end_date: minToDate(Math.max(leg.end_time, leg.start_time + 1)),
          color: isLoad
            ? ORDER_PALETTE[(Number(leg.job_id) - 1) % ORDER_PALETTE.length]
            : '#eaf2fb',
          kind: isLoad ? 'agv_loaded' : 'agv_empty',
          detailTitle: `${a.name}（${isLoad ? '重载' : '空驶'}）`,
          kindLabel: isLoad ? 'AGV 重载' : 'AGV 空驶',
          orderCode: `J${leg.job_id} OP${leg.op_index}`,
          resourceName: `${a.name} (${fromTxt} -> ${toTxt})`,
          tStart: leg.start_time,
          tEnd: leg.end_time,
          clockRange: `${minToClock(leg.start_time)} ~ ${minToClock(leg.end_time)}`,
        })
      }
      agvChildren.sort((x, y) => x.tStart - y.tStart)
      data.push(...agvChildren)
    }
  } else {
    for (const o of sol.order_stats || []) {
      const pid = `O_${o.order_code}`
      data.push({
        id: pid,
        text: o.order_code,
        meta: o.on_time ? '准时' : `延期+${o.delay || 0}`,
        tDur: `${o.processing_time}`,
        start_date: minToDate(o.start_time),
        end_date: minToDate(Math.max(o.completion_time, o.start_time + 1)),
        open: true,
        isRowParent: true,
        rowStatus: o.on_time ? 'ONLINE' : 'FAULT',
      })
      const ops = (sol.op_events || [])
        .filter((e) => e.order_code === o.order_code)
        .sort((a, b) => a.op_index - b.op_index)
      let prevId = null
      for (const ev of ops) {
        const id = `OOP_${o.order_code}_${ev.op_index}`
        data.push({
          id,
          parent: pid,
          text: `OP${ev.op_index} ${ev.stage_name}`,
          meta: `M${ev.machine_id}`,
          tDur: `${ev.processing_time}`,
          start_date: minToDate(ev.start_time),
          end_date: minToDate(Math.max(ev.end_time, ev.start_time + 1)),
          color: ev.is_frozen
            ? '#6c7a89'
            : ORDER_PALETTE[(Number(ev.job_id) - 1) % ORDER_PALETTE.length],
          kind: 'op',
          detailTitle: `${o.order_code} OP${ev.op_index}`,
          kindLabel: '工单工序',
          orderCode: o.order_code,
          resourceName: `M${ev.machine_id}`,
          tStart: ev.start_time,
          tEnd: ev.end_time,
          clockRange: `${minToClock(ev.start_time)} ~ ${minToClock(ev.end_time)}`,
          kwh: energyToKwh(ev.processing_energy),
          isCritical: Boolean(ev.is_critical),
          isFrozen: Boolean(ev.is_frozen),
        })
        if (prevId) links.push({ id: `L_${prevId}_${id}`, source: prevId, target: id, type: '0' })
        prevId = id
      }
    }
  }
  return { data, links }
}

function rebuildChart() {
  if (!initialized || !props.solution) return
  gantt.clearAll()
  gantt.config.start_date = minToDate(0)
  gantt.config.end_date = minToDate(Math.max(60, Number(props.solution.cmax || 60) + 30))
  gantt.parse(buildDataset(props.solution))
  gantt.render()
}

function switchMode(mode) {
  viewMode.value = mode
  rebuildChart()
}

function setZoom(level) {
  zoomLevel.value = level
  if (!initialized) return
  buildScaleConfig(level)
  gantt.render()
}

function expandAll() {
  if (initialized) gantt.eachTask((t) => { if (t.isRowParent) gantt.open(t.id) })
}

function collapseAll() {
  if (initialized) gantt.eachTask((t) => { if (t.isRowParent) gantt.close(t.id) })
}

watch(() => props.solution, async () => { await nextTick(); initGantt(); rebuildChart() }, { immediate: true })
onMounted(async () => { await nextTick(); initGantt(); if (props.solution) rebuildChart() })
onActivated(async () => { await nextTick(); if (initialized) gantt.render() })
onBeforeUnmount(() => { eventIds.forEach((id) => gantt.detachEvent(id)); eventIds = []; initialized = false })
</script>
