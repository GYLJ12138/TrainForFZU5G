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
            @click="viewMode = 'machine'"
          >
            按机台与 AGV
          </button>
          <button
            type="button"
            class="sap-seg-btn"
            :class="{ active: viewMode === 'order' }"
            @click="viewMode = 'order'"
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
            @click="zoomLevel = z.value"
          >
            {{ z.label }}
          </button>
        </div>
      </div>

      <div class="gantt-legend">
        <span><i class="lg-box" style="background:#fff;border:1.5px solid #aa0808;"></i>关键路径</span>
        <span><i class="lg-box lg-changeover"></i>换型</span>
        <span><i class="lg-box" style="background:#6c7a89;border:1px dashed #1d2d3e;"></i>锁定</span>
        <span><i class="lg-box" style="background:#fefbf2;border:1px solid #d9e0e6;"></i>峰电</span>
        <span><i class="lg-box" style="background:#fdf4f4;border:1px solid #d9e0e6;"></i>尖峰</span>
        <span><i class="lg-box" style="background:#f2faf5;border:1px solid #d9e0e6;"></i>谷电</span>
      </div>
    </div>

    <div v-if="solution && rows.length" class="gb-scroll" :style="{ maxHeight: height }">
      <div class="gb-inner" :style="{ width: `${LABEL_COL_W + timelineWidthPx}px` }">
        <!-- Sticky Ruler Header -->
        <div class="gb-header">
          <div class="gb-corner">
            <span>{{ viewMode === 'machine' ? '资源 / 状态' : '工单 / 交期' }}</span>
            <span class="gb-corner-right">工时</span>
          </div>
          <div class="gb-ruler" :style="{ width: `${timelineWidthPx}px` }">
            <!-- Subtle TOU tariff indicator strip along bottom of ruler -->
            <div
              v-for="band in touBands"
              :key="`tb-${band.key}`"
              class="gb-ruler-tou"
              :class="`tier-${band.tier.toLowerCase()}`"
              :style="{ left: `${band.left}px`, width: `${band.width}px` }"
            ></div>
            <div
              v-for="tick in ticks"
              :key="tick.key"
              class="gb-tick"
              :class="{ 'is-major': tick.major }"
              :style="{ left: `${tick.left}px` }"
            >
              <span v-if="tick.label" class="gb-tick-label">{{ tick.label }}</span>
            </div>
          </div>
        </div>

        <!-- Body Rows + Full-Height TOU & Grid Backdrop -->
        <div class="gb-body">
          <div class="gb-backdrop" :style="{ left: `${LABEL_COL_W}px`, width: `${timelineWidthPx}px` }">
            <div
              v-for="band in touBands"
              :key="`bg-${band.key}`"
              class="gb-tou-band"
              :class="`tier-${band.tier.toLowerCase()}`"
              :style="{ left: `${band.left}px`, width: `${band.width}px` }"
            ></div>
            <div
              v-for="tick in ticks"
              :key="`gl-${tick.key}`"
              class="gb-gridline"
              :class="{ 'is-major': tick.major }"
              :style="{ left: `${tick.left}px` }"
            ></div>
          </div>

          <div
            v-for="row in rows"
            :key="row.id"
            class="gb-row"
            :class="{
              'is-divider': row.isDivider,
              'is-fault': row.isFault,
              'is-bottleneck': row.isBottleneck,
            }"
          >
            <div class="gb-label" :title="row.tooltip">
              <div class="gb-label-main">
                <span class="gb-res-name">{{ row.name }}</span>
                <span
                  v-if="row.badge"
                  class="gb-res-badge"
                  :class="row.badgeClass"
                >{{ row.badge }}</span>
              </div>
              <span class="gb-res-dur">{{ row.durText }}</span>
            </div>

            <div class="gb-lane" :style="{ width: `${timelineWidthPx}px` }">
              <!-- Order span guide line -->
              <div
                v-if="row.spanGuide"
                class="gb-span-guide"
                :style="{ left: `${row.spanGuide.left}px`, width: `${row.spanGuide.width}px` }"
              ></div>

              <!-- Bars -->
              <button
                v-for="bar in row.bars"
                :key="bar.id"
                type="button"
                class="gb-bar"
                :class="bar.barClass"
                :style="bar.style"
                @mouseenter="onBarEnter($event, bar)"
                @mousemove="onBarMove($event)"
                @mouseleave="onBarLeave"
                @click="openDetail(bar)"
              >
                <span v-if="bar.displayText" class="gb-bar-text">{{ bar.displayText }}</span>
              </button>

              <!-- Order due_date marker -->
              <div
                v-if="row.dueMarker"
                class="gb-due-marker"
                :class="{ 'is-late': row.dueMarker.isLate }"
                :style="{ left: `${row.dueMarker.left}px` }"
                :title="row.dueMarker.title"
              ></div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div v-else class="gb-empty">暂无排产数据</div>

    <!-- Viewport-clamped Hover Tooltip -->
    <div
      v-if="hoverBar"
      class="gb-tooltip"
      :style="tooltipStyle"
    >
      <div class="gb-tt-title">{{ hoverBar.detailTitle }}</div>
      <div v-if="hoverBar.orderCode">工单：{{ hoverBar.orderCode }}</div>
      <div>资源：{{ hoverBar.resourceName }}</div>
      <div>时段：{{ hoverBar.clockRange }}（{{ hoverBar.tDur }} 分钟）</div>
      <div v-if="hoverBar.transitionType">色系换型：{{ hoverBar.transitionType }}</div>
      <div v-if="hoverBar.kwh !== undefined">估算耗电：{{ hoverBar.kwh }} 度</div>
      <div v-if="hoverBar.isCritical" class="gb-tt-flag">关键路径工序</div>
      <div v-if="hoverBar.isFrozen" class="gb-tt-flag">已锁定任务</div>
    </div>

    <el-drawer v-model="detailOpen" :title="selectedTask?.detailTitle || '任务详情'" size="360px">
      <el-descriptions v-if="selectedTask" :column="1" border size="small">
        <el-descriptions-item label="类型">{{ selectedTask.kindLabel }}</el-descriptions-item>
        <el-descriptions-item label="工单">{{ selectedTask.orderCode || '-' }}</el-descriptions-item>
        <el-descriptions-item v-if="selectedTask.transitionType" label="洗缸类型">
          {{ selectedTask.transitionType }}
        </el-descriptions-item>
        <el-descriptions-item label="内容">{{ selectedTask.fullText || selectedTask.detailTitle }}</el-descriptions-item>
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
import { computed, ref } from 'vue'
import { ORDER_PALETTE, energyToKwh, minToClock, store, touTierForHour } from '../store'

const props = defineProps({
  solution: { type: Object, default: null },
  height: { type: String, default: '360px' },
})

const LABEL_COL_W = 248

const ZOOM_OPTIONS = [
  { value: '15m', label: '15分', pxPerMin: 3.2, minorStep: 15, majorStep: 60 },
  { value: '30m', label: '30分', pxPerMin: 2.2, minorStep: 30, majorStep: 60 },
  { value: '1h', label: '1小时', pxPerMin: 1.45, minorStep: 30, majorStep: 60 },
  { value: '2h', label: '2小时', pxPerMin: 0.9, minorStep: 60, majorStep: 120 },
]

const viewMode = ref('machine')
const zoomLevel = ref('1h')
const detailOpen = ref(false)
const selectedTask = ref(null)
const hoverBar = ref(null)
const pointerX = ref(0)
const pointerY = ref(0)

const activeZoom = computed(
  () => ZOOM_OPTIONS.find((z) => z.value === zoomLevel.value) || ZOOM_OPTIONS[2]
)
const pxPerMin = computed(() => activeZoom.value.pxPerMin)

// 估算 12px 字体下字符串像素宽度（中文略宽，宁紧勿松避免半字截断）
function estimateTextPx(text) {
  let w = 0
  for (const ch of String(text || '')) {
    w += ch.charCodeAt(0) > 127 ? 13 : 7.4
  }
  return w
}

function gateBarText(barPxWidth, candidates) {
  // 左右 padding 4px*2 + 边框 1.5px*2 + 安全余量 3px = 14px
  const avail = Math.max(0, barPxWidth - 14)
  for (const txt of candidates) {
    if (!txt) continue
    if (estimateTextPx(txt) <= avail) return txt
  }
  return ''
}

const totalMinutes = computed(() => {
  const sol = props.solution
  if (!sol) return 360
  let maxEnd = Math.max(60, Number(sol.cmax || 0))
  if (viewMode.value === 'order') {
    for (const o of sol.order_stats || []) {
      const due = Number(o.due_date || 0)
      if (due > maxEnd && due < maxEnd + 480) maxEnd = due
    }
  }
  // 向上对齐整小时并保留 30 分钟尾白
  return Math.ceil((maxEnd + 30) / 60) * 60
})

const timelineWidthPx = computed(() => Math.round(totalMinutes.value * pxPerMin.value))

const ticks = computed(() => {
  const list = []
  const z = activeZoom.value
  const total = totalMinutes.value
  for (let m = 0; m <= total; m += z.minorStep) {
    const major = m % z.majorStep === 0
    let label = ''
    if (major) {
      label = minToClock(m)
    } else if (z.value === '15m') {
      label = `:${String((Number(store.overview?.settings?.shift_start_hour ?? 8) * 60 + m) % 60).padStart(2, '0')}`
    } else if (z.value === '30m') {
      label = minToClock(m)
    }
    list.push({
      key: m,
      left: Math.round(m * pxPerMin.value),
      major,
      label,
    })
  }
  return list
})

const touBands = computed(() => {
  if (!store.overview?.settings?.tou_enabled) return []
  const startHour = Number(store.overview?.settings?.shift_start_hour ?? 8)
  const total = totalMinutes.value
  const bands = []
  let cursor = 0
  let seq = 0
  while (cursor < total) {
    const absMin = startHour * 60 + cursor
    const h = Math.floor(absMin / 60)
    const nextHourMin = (h + 1) * 60 - startHour * 60
    const end = Math.min(total, nextHourMin)
    const tier = touTierForHour(h)
    if (tier !== 'FLAT') {
      const prev = bands[bands.length - 1]
      if (prev && prev.tier === tier && prev.end === cursor) {
        prev.end = end
        prev.width = (prev.end - prev.start) * pxPerMin.value
      } else {
        bands.push({
          key: seq++,
          tier,
          start: cursor,
          end,
          left: cursor * pxPerMin.value,
          width: (end - cursor) * pxPerMin.value,
        })
      }
    }
    cursor = end
  }
  return bands
})

function buildOpBar(ev, resourceName, kindLabel, useOrderView, ppm) {
  const start = Number(ev.start_time || 0)
  const end = Math.max(start, Number(ev.end_time || 0))
  const dur = Math.max(0, end - start)
  const rawW = dur * ppm
  const width = Math.max(3, rawW)
  const fullText = useOrderView
    ? `OP${ev.op_index} ${ev.stage_name}`
    : `J${ev.job_id}-${ev.op_index} ${ev.stage_name}`
  const shortText = useOrderView ? `OP${ev.op_index}` : `J${ev.job_id}-${ev.op_index}`
  const bg = ev.is_frozen
    ? '#6c7a89'
    : ORDER_PALETTE[(Number(ev.job_id) - 1) % ORDER_PALETTE.length]

  const candidates =
    rawW >= 42 ? [fullText, shortText] : []

  return {
    id: `${useOrderView ? 'OOP' : 'OP'}_${ev.order_code}_${ev.op_index}`,
    kind: 'op',
    barClass: {
      'gb-bar-op': true,
      'is-frozen': Boolean(ev.is_frozen),
      'is-critical': Boolean(ev.is_critical),
    },
    style: {
      left: `${start * ppm}px`,
      width: `${width}px`,
      backgroundColor: bg,
    },
    displayText: gateBarText(rawW, candidates),
    fullText,
    detailTitle: `${ev.order_code} OP${ev.op_index}（${ev.stage_name}）`,
    kindLabel,
    orderCode: ev.order_code,
    resourceName,
    tDur: Math.round(dur),
    clockRange: `${minToClock(start)} ~ ${minToClock(end)}`,
    kwh: energyToKwh(ev.processing_energy),
    isCritical: Boolean(ev.is_critical),
    isFrozen: Boolean(ev.is_frozen),
  }
}

const rows = computed(() => {
  const sol = props.solution
  if (!sol) return []
  const ppm = pxPerMin.value
  const result = []

  if (viewMode.value === 'machine') {
    for (const m of sol.machine_stats || []) {
      const bars = []
      const changeovers = (sol.changeover_events || []).filter(
        (c) => c.machine_id === m.machine_id
      )
      for (let i = 0; i < changeovers.length; i++) {
        const co = changeovers[i]
        const start = Number(co.start_time || 0)
        const end = Math.max(start, Number(co.end_time || 0))
        const dur = Math.max(0, end - start)
        const rawW = dur * ppm
        const transLabel = co.transition_type || '异款换型'
        bars.push({
          id: `CO_${m.machine_id}_${i}`,
          kind: 'changeover',
          barClass: { 'gb-bar-changeover': true },
          style: {
            left: `${start * ppm}px`,
            width: `${Math.max(3, rawW)}px`,
          },
          // 换型条永远不渲染文字，悬停/点击查看详情
          displayText: '',
          fullText: transLabel,
          detailTitle: `换型 ${m.name}（${transLabel}）`,
          kindLabel: '色系梯度换型',
          transitionType:
            co.from_color_label && co.to_color_label
              ? `${co.from_color_label} -> ${co.to_color_label}（${transLabel}）`
              : transLabel,
          orderCode: `${co.from_style} -> ${co.to_style}`,
          resourceName: m.name,
          tDur: Math.round(dur),
          clockRange: `${minToClock(start)} ~ ${minToClock(end)}`,
          isCritical: false,
          isFrozen: false,
        })
      }

      const ops = (sol.op_events || []).filter((e) => e.machine_id === m.machine_id)
      for (const ev of ops) {
        bars.push(
          buildOpBar(
            ev,
            `${m.name}（${ev.agv_id ? 'AGV' + ev.agv_id : '同机免运'}）`,
            '加工工序',
            false,
            ppm
          )
        )
      }

      const badge =
        m.status === 'FAULT'
          ? '故障'
          : m.is_bottleneck
            ? '瓶颈'
            : `${m.utilization_pct}%`
      const badgeClass =
        m.status === 'FAULT'
          ? 'is-danger'
          : m.is_bottleneck
            ? 'is-warn'
            : 'is-muted'

      result.push({
        id: `M_${m.machine_id}`,
        name: m.name,
        badge,
        badgeClass,
        durText: m.processing_time ? `${Math.round(m.processing_time)}分` : '-',
        isFault: m.status === 'FAULT',
        isBottleneck: Boolean(m.is_bottleneck) && m.status !== 'FAULT',
        isDivider: false,
        tooltip: `${m.name}｜状态：${badge}｜加工时长：${Math.round(m.processing_time || 0)} 分钟`,
        bars,
      })
    }

    const agvs = sol.agv_stats || []
    agvs.forEach((a, idx) => {
      const bars = []
      const legs = (sol.agv_events || []).filter((g) => g.agv_id === a.agv_id)
      for (let i = 0; i < legs.length; i++) {
        const leg = legs[i]
        const isLoad = leg.leg_type === 'loaded'
        const start = Number(leg.start_time || 0)
        const end = Math.max(start, Number(leg.end_time || 0))
        const dur = Math.max(0, end - start)
        const rawW = dur * ppm
        const fromTxt = leg.from_loc === 0 ? 'LU' : `M${leg.from_loc}`
        const toTxt = leg.to_loc === 0 ? 'LU' : `M${leg.to_loc}`
        const loadTxt = `J${leg.job_id}`
        bars.push({
          id: `LEG_${a.agv_id}_${i}`,
          kind: isLoad ? 'agv_loaded' : 'agv_empty',
          barClass: {
            'gb-bar-agv-loaded': isLoad,
            'gb-bar-agv-empty': !isLoad,
          },
          style: {
            left: `${start * ppm}px`,
            width: `${Math.max(3, rawW)}px`,
            ...(isLoad
              ? {
                  backgroundColor:
                    ORDER_PALETTE[(Number(leg.job_id) - 1) % ORDER_PALETTE.length],
                }
              : {}),
          },
          // 空驶永远不写字；重载仅在宽于 36px 且估算文字放得下时显示 J{id}
          displayText: isLoad && rawW >= 36 ? gateBarText(rawW, [loadTxt]) : '',
          fullText: isLoad
            ? `重载 J${leg.job_id}-${leg.op_index} (${fromTxt}->${toTxt})`
            : `空驶 (${fromTxt}->${toTxt})`,
          detailTitle: `${a.name}（${isLoad ? '重载' : '空驶'}）`,
          kindLabel: isLoad ? 'AGV 重载' : 'AGV 空驶',
          orderCode: `J${leg.job_id} OP${leg.op_index}`,
          resourceName: `${a.name} (${fromTxt} -> ${toTxt})`,
          tDur: Math.round(dur),
          clockRange: `${minToClock(start)} ~ ${minToClock(end)}`,
          isCritical: false,
          isFrozen: false,
        })
      }

      result.push({
        id: `A_${a.agv_id}`,
        name: a.name,
        badge: `${a.trips}趟`,
        badgeClass: 'is-muted',
        durText: `${Math.round(a.loaded_time || 0)}分`,
        isFault: false,
        isBottleneck: false,
        isDivider: idx === 0 && result.length > 0,
        tooltip: `${a.name}｜任务：${a.trips} 趟｜重载时长：${Math.round(a.loaded_time || 0)} 分钟`,
        bars,
      })
    })
  } else {
    for (const o of sol.order_stats || []) {
      const ops = (sol.op_events || [])
        .filter((e) => e.order_code === o.order_code)
        .sort((a, b) => a.op_index - b.op_index)
      const bars = ops.map((ev) =>
        buildOpBar(ev, `M${ev.machine_id}`, '工单工序', true, ppm)
      )
      const spanStart = Number(o.start_time || 0)
      const spanEnd = Math.max(spanStart, Number(o.completion_time || 0))
      const due = Number(o.due_date || 0)
      const isLate = !o.on_time

      result.push({
        id: `O_${o.order_code}`,
        name: o.order_code,
        badge: isLate ? `延期+${Math.round(o.delay || 0)}` : '准时',
        badgeClass: isLate ? 'is-danger' : 'is-success',
        durText: `${Math.round(o.processing_time || 0)}分`,
        isFault: isLate,
        isBottleneck: false,
        isDivider: false,
        tooltip: `${o.order_code}｜${o.fabric_name || o.style_code || ''}｜交期 ${minToClock(due)}`,
        spanGuide:
          spanEnd > spanStart
            ? { left: spanStart * ppm, width: (spanEnd - spanStart) * ppm }
            : null,
        dueMarker:
          due > 0 && due <= totalMinutes.value
            ? {
                left: due * ppm,
                isLate,
                title: `交期 ${minToClock(due)}${isLate ? `（延期 ${Math.round(o.delay || 0)} 分钟）` : '（准时）'}`,
              }
            : null,
        bars,
      })
    }
  }

  return result
})

const tooltipStyle = computed(() => {
  const vw = typeof window !== 'undefined' ? window.innerWidth : 1440
  const vh = typeof window !== 'undefined' ? window.innerHeight : 900
  const boxW = 240
  const boxH = 148
  const left =
    pointerX.value + 14 + boxW > vw ? Math.max(8, pointerX.value - boxW - 10) : pointerX.value + 14
  const top =
    pointerY.value + 14 + boxH > vh ? Math.max(8, pointerY.value - boxH - 10) : pointerY.value + 14
  return { left: `${left}px`, top: `${top}px` }
})

function onBarEnter(e, bar) {
  pointerX.value = e.clientX
  pointerY.value = e.clientY
  hoverBar.value = bar
}

function onBarMove(e) {
  pointerX.value = e.clientX
  pointerY.value = e.clientY
}

function onBarLeave() {
  hoverBar.value = null
}

function openDetail(bar) {
  selectedTask.value = bar
  detailOpen.value = true
}
</script>
