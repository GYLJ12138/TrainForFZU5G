<template>
  <div class="sap-section">
    <div class="sap-section-header">
      <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap;">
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

        <el-button
          v-if="editable && viewMode === 'machine'"
          size="small"
          :type="editMode ? 'primary' : 'default'"
          :plain="editMode"
          :icon="Rank"
          @click="editMode = !editMode"
        >
          {{ editMode ? '退出微调' : '人工微调' }}
        </el-button>

        <el-button
          size="small"
          :type="simOpen ? 'primary' : 'default'"
          :plain="simOpen"
          :icon="VideoPlay"
          @click="toggleSimPanel"
        >
          {{ simOpen ? '关闭推演' : '排程推演' }}
        </el-button>

        <el-button
          v-if="hasHighlight"
          size="small"
          link
          type="primary"
          @click="$emit('clear-highlight')"
        >
          取消高亮
        </el-button>
      </div>

      <div class="gantt-legend">
        <span><i class="lg-box" style="background:#fff;border:1.5px solid #aa0808;"></i>关键路径</span>
        <span><i class="lg-box lg-changeover"></i>换型</span>
        <span><i class="lg-box" style="background:#0070f2;border:1.5px solid #004098;"></i>生产中</span>
        <span><i class="lg-box" style="background:#256f3a;border:1px solid #164a24;"></i>已完工</span>
        <span><i class="lg-box" style="background:#6c7a89;border:1px dashed #1d2d3e;"></i>锁定</span>
        <span><i class="lg-box" style="background:#fefbf2;border:1px solid #d9e0e6;"></i>峰电</span>
        <span><i class="lg-box" style="background:#fdf4f4;border:1px solid #d9e0e6;"></i>尖峰</span>
        <span><i class="lg-box" style="background:#f2faf5;border:1px solid #d9e0e6;"></i>谷电</span>
      </div>
    </div>

    <div v-if="editMode && viewMode === 'machine'" class="gb-edit-banner">
      <el-icon :size="14"><Rank /></el-icon>
      <span>人工微调已开启：拖动未锁定工序条可调整机台与开工时刻（5 分钟吸附）；也可点击工序条在右侧抽屉精确改派。</span>
    </div>

    <!-- 基于真实排程结果的实时仿真推演播放条（零造假，逐分钟按 op_events / agv_events 计算） -->
    <div v-if="simOpen && solution" class="gb-sim-bar">
      <div class="gb-sim-controls">
        <el-button
          size="small"
          type="primary"
          :icon="simPlaying ? VideoPause : VideoPlay"
          @click="toggleSimPlay"
        >
          {{ simPlaying ? '暂停' : '播放' }}
        </el-button>
        <el-button size="small" :icon="RefreshLeft" @click="resetSim">重置</el-button>
        <div class="sap-segmented">
          <button
            v-for="sp in [2, 10, 30]"
            :key="sp"
            type="button"
            class="sap-seg-btn"
            :class="{ active: simSpeed === sp }"
            @click="simSpeed = sp"
          >
            {{ sp }}×
          </button>
        </div>
        <span class="gb-sim-clock">{{ minToClock(simTime, true) }}</span>
      </div>

      <input
        v-model.number="simTime"
        type="range"
        :min="0"
        :max="simMaxTime"
        step="1"
        class="gb-sim-slider"
      />

      <div class="gb-sim-metrics">
        <span class="gb-sim-kv">在产机台<strong class="gb-sim-num w-2">{{ simSnapshot.activeMachines }}</strong></span>
        <span class="gb-sim-kv">换型中<strong class="gb-sim-num w-2">{{ simSnapshot.activeChangeovers }}</strong></span>
        <span class="gb-sim-kv">在途 AGV<strong class="gb-sim-num w-2">{{ simSnapshot.activeAgvs }}</strong></span>
        <span class="gb-sim-kv">已完工序<strong class="gb-sim-num w-5">{{ simSnapshot.doneOps }}/{{ simSnapshot.totalOps }}</strong></span>
        <span class="gb-sim-kv">累计耗电<strong class="gb-sim-num w-5">{{ simSnapshot.cumKwh.toFixed(1) }}</strong>度</span>
      </div>
    </div>

    <!-- 推演实时态势板（固定网格零抖动：每台机台 + 每台 AGV 此刻在做什么） -->
    <div v-if="simOpen && solution" class="gb-sim-board">
      <div class="gb-sim-machines">
        <div
          v-for="m in simSnapshot.machineStates"
          :key="`sm-${m.machine_id}`"
          class="gb-sim-chip"
          :class="`is-${m.state}`"
        >
          <span class="gb-sim-chip-id">M{{ m.machine_id }}</span>
          <span class="gb-sim-chip-text">{{ m.label }}</span>
        </div>
      </div>
      <div class="gb-sim-agvs">
        <div
          v-for="a in simSnapshot.agvStates"
          :key="`sa-${a.agv_id}`"
          class="gb-sim-chip"
          :class="`is-${a.state}`"
        >
          <span class="gb-sim-chip-id">AGV{{ a.agv_id }}</span>
          <span class="gb-sim-chip-text">{{ a.label }}</span>
        </div>
      </div>
    </div>

    <div
      v-if="solution && rows.length"
      ref="scrollContainerRef"
      class="gb-scroll"
      :style="{ maxHeight: height }"
    >
      <div class="gb-inner" :style="{ width: `${LABEL_COL_W + timelineWidthPx}px` }">
        <!-- Sticky Ruler Header -->
        <div class="gb-header">
          <div class="gb-corner">
            <span>{{ viewMode === 'machine' ? '资源 / 状态' : '工单 / 交期' }}</span>
            <span class="gb-corner-right">工时</span>
          </div>
          <div class="gb-ruler" :style="{ width: `${timelineWidthPx}px` }">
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
        <div ref="bodyRef" class="gb-body">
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
            <div
              v-if="simOpen"
              class="gb-sim-cursor"
              :style="{ left: `${simTime * pxPerMin}px` }"
            ></div>
          </div>

          <div
            v-for="row in rows"
            :key="row.id"
            :data-row-id="row.id"
            :data-machine-id="row.machineId ?? ''"
            class="gb-row"
            :class="{
              'is-divider': row.isDivider,
              'is-fault': row.isFault,
              'is-bottleneck': row.isBottleneck,
              'is-highlighted': isRowHighlighted(row),
            }"
          >
            <div class="gb-label" :title="row.tooltip">
              <div class="gb-label-main">
                <MesIcon
                  v-if="row.iconType === 'loom'"
                  name="loom"
                  :size="14"
                  :class="row.iconClass"
                />
                <MesIcon
                  v-else-if="row.iconType === 'agv'"
                  name="agv"
                  :size="14"
                  class="icon-muted"
                />
                <MesIcon
                  v-else-if="row.iconType === 'swatch'"
                  name="swatch"
                  :size="13"
                  :color-group="row.colorGroup"
                />
                <span class="gb-res-name">{{ row.name }}</span>
                <span
                  v-if="row.badge"
                  class="gb-res-badge"
                  :class="row.badgeClass"
                >
                  <el-icon v-if="row.badgeIcon === 'fault'" :size="11" class="gb-badge-ico"><WarningFilled /></el-icon>
                  <el-icon v-else-if="row.badgeIcon === 'warn'" :size="11" class="gb-badge-ico"><Warning /></el-icon>
                  {{ row.badge }}
                </span>
              </div>
              <span class="gb-res-dur">{{ row.durText }}</span>
            </div>

            <div class="gb-lane" :style="{ width: `${timelineWidthPx}px` }">
              <div
                v-if="row.spanGuide"
                class="gb-span-guide"
                :style="{ left: `${row.spanGuide.left}px`, width: `${row.spanGuide.width}px` }"
              ></div>

              <button
                v-for="bar in row.bars"
                :key="bar.id"
                type="button"
                class="gb-bar"
                :class="[
                  bar.barClass,
                  {
                    'is-order-hl': highlightOrderCode && bar.orderCode === highlightOrderCode,
                    'is-dimmed': highlightOrderCode && bar.orderCode !== highlightOrderCode,
                    'is-draggable': editMode && viewMode === 'machine' && bar.kind === 'op' && !bar.isFrozen,
                    'is-dragging': dragState && dragState.bar.id === bar.id,
                    'is-sim-active': simOpen && isBarSimActive(bar),
                    'is-sim-done': simOpen && isBarSimDone(bar),
                  },
                ]"
                :style="bar.style"
                @mouseenter="onBarEnter($event, bar)"
                @mousemove="onBarMove($event)"
                @mouseleave="onBarLeave"
                @pointerdown="onBarPointerDown($event, bar)"
                @click="onBarClick(bar)"
              >
                <el-icon v-if="bar.showLockIcon" :size="11" class="gb-lock-ico"><Lock /></el-icon>
                <span v-if="bar.execBadge && !bar.showLockIcon" class="gb-exec-dot">{{ bar.execBadge }}</span>
                <span v-if="bar.displayText" class="gb-bar-text">{{ bar.displayText }}</span>
              </button>

              <!-- 拖拽实时预览框 -->
              <div
                v-if="dragState && row.machineId === dragState.targetMachineId"
                class="gb-drag-ghost"
                :style="{
                  left: `${dragState.targetStart * pxPerMin}px`,
                  width: `${Math.max(12, dragState.duration * pxPerMin)}px`,
                }"
              >
                <span>M{{ dragState.targetMachineId }} · {{ minToClock(dragState.targetStart) }}</span>
              </div>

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
    <div v-if="hoverBar && !dragState" class="gb-tooltip" :style="tooltipStyle">
      <div class="gb-tt-title">{{ hoverBar.detailTitle }}</div>
      <div v-if="hoverBar.orderCode">工单：{{ hoverBar.orderCode }}</div>
      <div>资源：{{ hoverBar.resourceName }}</div>
      <div>时段：{{ hoverBar.clockRange }}（{{ hoverBar.tDur }} 分钟）</div>
      <div v-if="hoverBar.transitionType">色系换型：{{ hoverBar.transitionType }}</div>
      <div v-if="hoverBar.kwh !== undefined">估算耗电：{{ hoverBar.kwh }} 度</div>
      <div v-if="hoverBar.isCritical" class="gb-tt-flag">关键路径工序</div>
      <div v-if="hoverBar.execStatusLabel">现场状态：{{ hoverBar.execStatusLabel }}</div>
      <div v-if="hoverBar.actualClockRange">实报时段：{{ hoverBar.actualClockRange }}</div>
      <div v-if="hoverBar.operatorText">当班人员：{{ hoverBar.operatorText }}</div>
      <div v-if="hoverBar.isFrozen" class="gb-tt-flag">已锁定任务</div>
    </div>

    <el-drawer v-model="detailOpen" :title="selectedTask?.detailTitle || '任务详情'" size="380px">
      <el-descriptions v-if="selectedTask" :column="1" border size="small">
        <el-descriptions-item label="类型">{{ selectedTask.kindLabel }}</el-descriptions-item>
        <el-descriptions-item label="工单">{{ selectedTask.orderCode || '-' }}</el-descriptions-item>
        <el-descriptions-item v-if="selectedTask.transitionType" label="洗缸类型">
          {{ selectedTask.transitionType }}
        </el-descriptions-item>
        <el-descriptions-item label="内容">{{ selectedTask.fullText || selectedTask.detailTitle }}</el-descriptions-item>
        <el-descriptions-item label="资源">{{ selectedTask.resourceName }}</el-descriptions-item>
        <el-descriptions-item label="计划时段">{{ selectedTask.clockRange }}</el-descriptions-item>
        <el-descriptions-item v-if="selectedTask.actualClockRange" label="实报时段">
          {{ selectedTask.actualClockRange }}
        </el-descriptions-item>
        <el-descriptions-item v-if="selectedTask.execStatusLabel" label="现场执行">
          {{ selectedTask.execStatusLabel }}{{ selectedTask.operatorText ? `（${selectedTask.operatorText}）` : '' }}
        </el-descriptions-item>
        <el-descriptions-item label="持续时长">{{ selectedTask.tDur }} 分钟</el-descriptions-item>
        <el-descriptions-item v-if="selectedTask.kwh !== undefined" label="估算耗电">
          {{ selectedTask.kwh }} 度
        </el-descriptions-item>
        <el-descriptions-item label="关键路径">{{ selectedTask.isCritical ? '是' : '否' }}</el-descriptions-item>
        <el-descriptions-item v-if="selectedTask.isFrozen" label="状态">已锁定</el-descriptions-item>
      </el-descriptions>

      <div
        v-if="selectedTask && editable && selectedTask.kind === 'op' && !selectedTask.isFrozen"
        class="gb-reassign-box"
      >
        <div class="gb-reassign-title">人工改派机台与开工时刻</div>
        <el-form label-position="top" size="small">
          <el-form-item label="目标机台（仅列出工艺候选且在线机台）">
            <el-select v-model="reassignForm.target_machine_id" style="width: 100%;">
              <el-option
                v-for="opt in candidateMachineOptions"
                :key="opt.machine_id"
                :label="opt.label"
                :value="opt.machine_id"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="目标开工挂钟时刻">
            <div style="display: flex; gap: 8px; width: 100%; align-items: center;">
              <el-select v-model="reassignForm.day_offset" style="width: 84px;" @change="syncMinutesFromClock">
                <el-option label="今日" :value="0" />
                <el-option label="次日" :value="1" />
                <el-option label="第3天" :value="2" />
              </el-select>
              <input
                v-model="reassignForm.clock_hhmm"
                type="time"
                step="300"
                class="gb-time-input"
                @change="syncMinutesFromClock"
              />
            </div>
            <div class="sap-meta-text" style="margin-top: 4px;">
              折合班次偏移 {{ reassignForm.target_start_time }} 分钟（开班 {{ String(store.overview?.settings?.shift_start_hour ?? 8).padStart(2, '0') }}:00）
            </div>
          </el-form-item>
          <el-button type="primary" size="small" :loading="reassigning" @click="submitDrawerReassign">
            应用改派
          </el-button>
        </el-form>
      </div>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { Lock, Rank, RefreshLeft, VideoPause, VideoPlay, Warning, WarningFilled } from '@element-plus/icons-vue'
import { ORDER_PALETTE, energyToKwh, minToClock, store, touTierForHour } from '../store'
import MesIcon from './MesIcon.vue'

const props = defineProps({
  solution: { type: Object, default: null },
  height: { type: String, default: '360px' },
  orders: { type: Array, default: () => [] },
  editable: { type: Boolean, default: false },
  reassigning: { type: Boolean, default: false },
  highlightMachineId: { type: Number, default: null },
  highlightOrderCode: { type: String, default: '' },
})

const emit = defineEmits(['reassign', 'clear-highlight'])

const LABEL_COL_W = 248

const ZOOM_OPTIONS = [
  { value: '15m', label: '15分', pxPerMin: 3.2, minorStep: 15, majorStep: 60 },
  { value: '30m', label: '30分', pxPerMin: 2.2, minorStep: 30, majorStep: 60 },
  { value: '1h', label: '1小时', pxPerMin: 1.45, minorStep: 30, majorStep: 60 },
  { value: '2h', label: '2小时', pxPerMin: 0.9, minorStep: 60, majorStep: 120 },
]

const scrollContainerRef = ref(null)
const bodyRef = ref(null)
const viewMode = ref('machine')
const zoomLevel = ref('1h')
const editMode = ref(false)
const detailOpen = ref(false)
const selectedTask = ref(null)
const hoverBar = ref(null)
const pointerX = ref(0)
const pointerY = ref(0)
const dragState = ref(null)

// 真实排程仿真推演状态
const simOpen = ref(false)
const simPlaying = ref(false)
const simTime = ref(0)
const simSpeed = ref(10)
let simRafId = null
let simLastTs = 0

const simMaxTime = computed(() => Math.max(1, Math.ceil(Number(props.solution?.cmax || 60))))

function stopSimLoop() {
  simPlaying.value = false
  if (simRafId !== null) {
    cancelAnimationFrame(simRafId)
    simRafId = null
  }
}

function tickSim(ts) {
  if (!simPlaying.value) return
  if (!simLastTs) simLastTs = ts
  const dtSec = Math.min(0.1, (ts - simLastTs) / 1000)
  simLastTs = ts
  // 基准速率：1× = 每秒推进 2 分钟班次时间
  const next = simTime.value + dtSec * 2 * simSpeed.value
  if (next >= simMaxTime.value) {
    simTime.value = simMaxTime.value
    stopSimLoop()
    return
  }
  simTime.value = next
  simRafId = requestAnimationFrame(tickSim)
}

function toggleSimPanel() {
  simOpen.value = !simOpen.value
  if (!simOpen.value) {
    stopSimLoop()
  } else if (simTime.value >= simMaxTime.value) {
    simTime.value = 0
  }
}

function toggleSimPlay() {
  if (simPlaying.value) {
    stopSimLoop()
  } else {
    if (simTime.value >= simMaxTime.value) simTime.value = 0
    simPlaying.value = true
    simLastTs = 0
    simRafId = requestAnimationFrame(tickSim)
  }
}

function resetSim() {
  stopSimLoop()
  simTime.value = 0
}

function isBarSimActive(bar) {
  const s = Number(bar.startTime ?? -1)
  const e = Number(bar.endTime ?? -1)
  return s >= 0 && simTime.value >= s && simTime.value < e
}

function isBarSimDone(bar) {
  const e = Number(bar.endTime ?? -1)
  return e >= 0 && simTime.value >= e
}

const simSnapshot = computed(() => {
  const sol = props.solution
  if (!sol) {
    return {
      activeMachines: 0,
      activeChangeovers: 0,
      activeAgvs: 0,
      doneOps: 0,
      totalOps: 0,
      cumKwh: 0,
      machineStates: [],
      agvStates: [],
    }
  }
  const t = Number(simTime.value || 0)
  const factor = Number(store.overview?.settings?.energy_to_kwh ?? 0.02)
  const ops = sol.op_events || []
  const cos = sol.changeover_events || []
  const agvs = sol.agv_events || []

  let activeMachines = 0
  let doneOps = 0
  let cumRawEnergy = 0
  const activeOpByM = new Map()
  for (const ev of ops) {
    const s = Number(ev.start_time || 0)
    const e = Number(ev.end_time || 0)
    const dur = Math.max(1e-6, e - s)
    if (t >= s && t < e) {
      activeMachines += 1
      activeOpByM.set(Number(ev.machine_id), ev)
    }
    if (t >= e) doneOps += 1
    if (t > s) {
      const frac = Math.min(1, (t - s) / dur)
      cumRawEnergy += Number(ev.processing_energy || 0) * frac
    }
  }
  let activeChangeovers = 0
  const activeCoByM = new Map()
  for (const co of cos) {
    if (t >= Number(co.start_time || 0) && t < Number(co.end_time || 0)) {
      activeChangeovers += 1
      activeCoByM.set(Number(co.machine_id), co)
    }
  }
  let activeAgvs = 0
  const activeLegByA = new Map()
  for (const leg of agvs) {
    if (t >= Number(leg.start_time || 0) && t < Number(leg.end_time || 0)) {
      activeAgvs += 1
      activeLegByA.set(Number(leg.agv_id), leg)
    }
  }

  const machineStates = (sol.machine_stats || []).map((m) => {
    const mid = Number(m.machine_id)
    if (m.status === 'FAULT') return { machine_id: mid, state: 'fault', label: '故障停机' }
    const ev = activeOpByM.get(mid)
    if (ev) return { machine_id: mid, state: 'run', label: `J${ev.job_id}-${ev.op_index} ${ev.stage_name}` }
    const co = activeCoByM.get(mid)
    if (co) return { machine_id: mid, state: 'co', label: `换型 ${co.transition_type || ''}`.trim() }
    return { machine_id: mid, state: 'idle', label: '空闲待料' }
  })

  const agvStates = (sol.agv_stats || []).map((a) => {
    const aid = Number(a.agv_id)
    const leg = activeLegByA.get(aid)
    if (!leg) return { agv_id: aid, state: 'idle', label: '待命' }
    const fromTxt = leg.from_loc === 0 ? 'LU' : `M${leg.from_loc}`
    const toTxt = leg.to_loc === 0 ? 'LU' : `M${leg.to_loc}`
    if (leg.leg_type === 'loaded') {
      return { agv_id: aid, state: 'load', label: `重载 J${leg.job_id} ${fromTxt}→${toTxt}` }
    }
    return { agv_id: aid, state: 'co', label: `空驶 ${fromTxt}→${toTxt}` }
  })

  return {
    activeMachines,
    activeChangeovers,
    activeAgvs,
    doneOps,
    totalOps: ops.length,
    cumKwh: Number((cumRawEnergy * factor).toFixed(1)),
    machineStates,
    agvStates,
  }
})

const reassignForm = reactive({
  target_machine_id: null,
  target_start_time: 0,
  day_offset: 0,
  clock_hhmm: '08:00',
})

function syncClockFromMinutes(minutes) {
  const startH = Number(store.overview?.settings?.shift_start_hour ?? 8)
  const total = startH * 60 + Math.max(0, Math.round(Number(minutes || 0)))
  const dayOffset = Math.floor(total / 1440)
  const inDay = total % 1440
  const hh = String(Math.floor(inDay / 60)).padStart(2, '0')
  const mm = String(inDay % 60).padStart(2, '0')
  reassignForm.day_offset = Math.min(2, dayOffset)
  reassignForm.clock_hhmm = `${hh}:${mm}`
}

function syncMinutesFromClock() {
  const startH = Number(store.overview?.settings?.shift_start_hour ?? 8)
  const [hhStr, mmStr] = String(reassignForm.clock_hhmm || '08:00').split(':')
  const hh = Number(hhStr || 0)
  const mm = Number(mmStr || 0)
  const total = Number(reassignForm.day_offset || 0) * 1440 + hh * 60 + mm
  reassignForm.target_start_time = Math.max(0, total - startH * 60)
}

let suppressNextClick = false

const activeZoom = computed(
  () => ZOOM_OPTIONS.find((z) => z.value === zoomLevel.value) || ZOOM_OPTIONS[2]
)
const pxPerMin = computed(() => activeZoom.value.pxPerMin)

const hasHighlight = computed(
  () => Boolean(props.highlightMachineId || props.highlightOrderCode)
)

function estimateTextPx(text) {
  let w = 0
  for (const ch of String(text || '')) {
    w += ch.charCodeAt(0) > 127 ? 13 : 7.4
  }
  return w
}

function gateBarText(barPxWidth, candidates, extraChromePx = 0) {
  const avail = Math.max(0, barPxWidth - 14 - extraChromePx)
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

  const liveMap = store.overview?.dispatch_status_map || {}
  const live = liveMap[`${ev.order_code}#${ev.op_index}`] || null
  const execStatus = live?.status || ev.exec_status || ''
  const isLocked = Boolean(ev.is_frozen || live?.locked || execStatus === 'RUNNING' || execStatus === 'DONE')
  const isDone = execStatus === 'DONE'
  const isRunning = execStatus === 'RUNNING'
  const isDelayed = execStatus === 'DELAYED'

  let bg = ORDER_PALETTE[(Number(ev.job_id) - 1) % ORDER_PALETTE.length]
  if (isDone) bg = '#256f3a'
  else if (isLocked && !isRunning) bg = '#6c7a89'

  const showLockIcon = isLocked && !isDone && !isRunning && rawW >= 54
  const execBadge = isDone && rawW >= 32 ? '✓' : isRunning && rawW >= 32 ? '▶' : isDelayed && rawW >= 32 ? '!' : ''
  const extraChrome = showLockIcon ? 14 : execBadge ? 14 : 0
  const candidates = rawW >= 42 ? [fullText, shortText] : []

  const statusTextMap = {
    RUNNING: '生产中',
    DONE: '已完工',
    DELAYED: live?.abnormal_code ? `异常（${live.abnormal_code}）` : '异常/延期',
    BLOCKED: '设备故障阻塞',
  }
  const actualClockRange = live && live.actual_start !== null && live.actual_start !== undefined
    ? `${minToClock(live.actual_start)}${live.actual_end !== null && live.actual_end !== undefined ? ` ~ ${minToClock(live.actual_end)}` : '（在制）'}`
    : ''
  const operatorText = live ? [live.shift_name, live.operator_name].filter(Boolean).join(' · ') : ''

  return {
    id: `${useOrderView ? 'OOP' : 'OP'}_${ev.order_code}_${ev.op_index}`,
    kind: 'op',
    barClass: {
      'gb-bar-op': true,
      'is-frozen': isLocked && !isDone && !isRunning,
      'is-exec-done': isDone,
      'is-exec-running': isRunning,
      'is-exec-delayed': isDelayed,
      'is-critical': Boolean(ev.is_critical),
    },
    style: {
      left: `${start * ppm}px`,
      width: `${width}px`,
      backgroundColor: bg,
    },
    showLockIcon,
    execBadge,
    execStatusLabel: statusTextMap[execStatus] || '',
    actualClockRange,
    operatorText,
    displayText: gateBarText(rawW, candidates, extraChrome),
    fullText,
    detailTitle: `${ev.order_code} OP${ev.op_index}（${ev.stage_name}）`,
    kindLabel,
    orderCode: ev.order_code,
    opIndex: Number(ev.op_index),
    machineId: Number(ev.machine_id),
    startTime: start,
    endTime: end,
    resourceName,
    tDur: Math.round(dur),
    clockRange: `${minToClock(start)} ~ ${minToClock(end)}`,
    kwh: energyToKwh(ev.processing_energy),
    isCritical: Boolean(ev.is_critical),
    isFrozen: isLocked,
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
          showLockIcon: false,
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
          startTime: start,
          endTime: end,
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

      const isFault = m.status === 'FAULT'
      const isBottleneck = Boolean(m.is_bottleneck) && !isFault
      const badge = isFault ? '故障' : isBottleneck ? '瓶颈' : `${m.utilization_pct}%`
      const badgeClass = isFault ? 'is-danger' : isBottleneck ? 'is-warn' : 'is-muted'
      const badgeIcon = isFault ? 'fault' : isBottleneck ? 'warn' : ''
      const iconClass = isFault ? 'icon-danger' : isBottleneck ? 'icon-warn' : 'icon-muted'

      result.push({
        id: `M_${m.machine_id}`,
        machineId: Number(m.machine_id),
        name: m.name,
        iconType: 'loom',
        iconClass,
        badge,
        badgeClass,
        badgeIcon,
        durText: m.processing_time ? `${Math.round(m.processing_time)}分` : '-',
        isFault,
        isBottleneck,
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
          showLockIcon: false,
          displayText: isLoad && rawW >= 36 ? gateBarText(rawW, [loadTxt]) : '',
          fullText: isLoad
            ? `重载 J${leg.job_id}-${leg.op_index} (${fromTxt}->${toTxt})`
            : `空驶 (${fromTxt}->${toTxt})`,
          detailTitle: `${a.name}（${isLoad ? '重载' : '空驶'}）`,
          kindLabel: isLoad ? 'AGV 重载' : 'AGV 空驶',
          orderCode: `J${leg.job_id} OP${leg.op_index}`,
          resourceName: `${a.name} (${fromTxt} -> ${toTxt})`,
          startTime: start,
          endTime: end,
          tDur: Math.round(dur),
          clockRange: `${minToClock(start)} ~ ${minToClock(end)}`,
          isCritical: false,
          isFrozen: false,
        })
      }

      result.push({
        id: `A_${a.agv_id}`,
        machineId: null,
        name: a.name,
        iconType: 'agv',
        badge: `${a.trips}趟`,
        badgeClass: 'is-muted',
        badgeIcon: '',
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
        orderCode: o.order_code,
        name: o.order_code,
        iconType: 'swatch',
        colorGroup: o.color_group || 'MEDIUM',
        badge: isLate ? `延期+${Math.round(o.delay || 0)}` : '准时',
        badgeClass: isLate ? 'is-danger' : 'is-success',
        badgeIcon: isLate ? 'warn' : '',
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

const candidateMachineOptions = computed(() => {
  const t = selectedTask.value
  if (!t || t.kind !== 'op') return []
  const machineStats = props.solution?.machine_stats || []
  const msById = new Map(machineStats.map((m) => [Number(m.machine_id), m]))
  const order = (props.orders || []).find((o) => o.order_code === t.orderCode)
  const opSpec = order?.operations?.find((op) => Number(op.op_index) === Number(t.opIndex))
  if (opSpec?.options?.length) {
    return opSpec.options
      .filter((opt) => {
        const ms = msById.get(Number(opt.machine_id))
        return !ms || ms.status !== 'FAULT'
      })
      .map((opt) => {
        const ms = msById.get(Number(opt.machine_id))
        return {
          machine_id: Number(opt.machine_id),
          label: `${ms?.name || 'M' + opt.machine_id}（${opt.processing_time} 分 / ${opt.processing_power} kW）`,
        }
      })
  }
  return machineStats
    .filter((m) => m.status !== 'FAULT')
    .map((m) => ({ machine_id: Number(m.machine_id), label: m.name }))
})

function isRowHighlighted(row) {
  if (viewMode.value === 'machine' && props.highlightMachineId) {
    return Number(row.machineId) === Number(props.highlightMachineId)
  }
  if (viewMode.value === 'order' && props.highlightOrderCode) {
    return row.orderCode === props.highlightOrderCode
  }
  return false
}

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

function onBarClick(bar) {
  if (suppressNextClick) {
    suppressNextClick = false
    return
  }
  selectedTask.value = bar
  if (bar.kind === 'op' && !bar.isFrozen) {
    reassignForm.target_machine_id = bar.machineId
    reassignForm.target_start_time = Math.round(bar.startTime)
    syncClockFromMinutes(reassignForm.target_start_time)
  }
  detailOpen.value = true
}

function submitDrawerReassign() {
  const t = selectedTask.value
  if (!t || !reassignForm.target_machine_id) return
  emit('reassign', {
    order_code: t.orderCode,
    op_index: t.opIndex,
    target_machine_id: Number(reassignForm.target_machine_id),
    target_start_time: Number(reassignForm.target_start_time),
  })
  detailOpen.value = false
}

// 拖拽改派（5 分钟吸附 + 实时预览框）
let dragStartX = 0
let dragStartY = 0
let dragOriginStart = 0
let dragMoved = false
let dragActiveBar = null

function onBarPointerDown(e, bar) {
  if (!props.editable || !editMode.value || viewMode.value !== 'machine') return
  if (bar.kind !== 'op' || bar.isFrozen || e.button !== 0) return
  dragStartX = e.clientX
  dragStartY = e.clientY
  dragOriginStart = bar.startTime
  dragMoved = false
  dragActiveBar = bar
  window.addEventListener('pointermove', onWindowPointerMove)
  window.addEventListener('pointerup', onWindowPointerUp)
}

function onWindowPointerMove(e) {
  if (!dragActiveBar) return
  const dx = e.clientX - dragStartX
  const dy = e.clientY - dragStartY
  if (!dragMoved && Math.hypot(dx, dy) <= 4) return
  dragMoved = true
  hoverBar.value = null

  const deltaMin = dx / pxPerMin.value
  const targetStart = Math.max(0, Math.round((dragOriginStart + deltaMin) / 5) * 5)

  let targetMachineId = dragActiveBar.machineId
  if (bodyRef.value) {
    const rowEls = bodyRef.value.querySelectorAll('.gb-row[data-machine-id]')
    for (const el of rowEls) {
      const midStr = el.getAttribute('data-machine-id')
      if (!midStr) continue
      const rect = el.getBoundingClientRect()
      if (e.clientY >= rect.top && e.clientY <= rect.bottom) {
        targetMachineId = Number(midStr)
        break
      }
    }
  }

  dragState.value = {
    bar: dragActiveBar,
    duration: Math.max(1, dragActiveBar.endTime - dragActiveBar.startTime),
    targetMachineId,
    targetStart,
  }
}

function onWindowPointerUp() {
  window.removeEventListener('pointermove', onWindowPointerMove)
  window.removeEventListener('pointerup', onWindowPointerUp)
  if (dragMoved && dragState.value) {
    suppressNextClick = true
    const { bar, targetMachineId, targetStart } = dragState.value
    if (
      targetMachineId !== bar.machineId ||
      Math.abs(targetStart - bar.startTime) >= 1
    ) {
      emit('reassign', {
        order_code: bar.orderCode,
        op_index: bar.opIndex,
        target_machine_id: targetMachineId,
        target_start_time: targetStart,
      })
    }
  }
  dragState.value = null
  dragActiveBar = null
  dragMoved = false
}

watch(
  () => [props.highlightMachineId, props.highlightOrderCode],
  async ([mid, oc]) => {
    if (!mid && !oc) return
    await nextTick()
    if (!bodyRef.value) return
    if (mid && viewMode.value === 'machine') {
      const el = bodyRef.value.querySelector(`[data-row-id="M_${mid}"]`)
      el?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    } else if (oc && viewMode.value === 'order') {
      const el = bodyRef.value.querySelector(`[data-row-id="O_${oc}"]`)
      el?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    }
  }
)

onBeforeUnmount(() => {
  stopSimLoop()
  window.removeEventListener('pointermove', onWindowPointerMove)
  window.removeEventListener('pointerup', onWindowPointerUp)
})
</script>
