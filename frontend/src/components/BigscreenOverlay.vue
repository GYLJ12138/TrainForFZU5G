<template>
  <div class="bigscreen-mask">
    <div class="bs-top">
      <div>
        <div style="font-size: 21px; font-weight: 700;">
          {{ ov?.settings?.plant_name || '纺织智能制造' }} — 车间执行监控大屏
        </div>
        <div style="font-size: 12px; color: #9bb0cf; margin-top: 2px;">
          数据来源：SQLite 实时已发布排程与现场报工状态（只读投影视图）
        </div>
      </div>
      <div style="display: flex; align-items: center; gap: 16px;">
        <span style="font-family: Consolas, monospace; font-size: 18px; color: #66b1ff;">
          {{ clock }}
        </span>
        <el-button size="small" type="primary" plain @click="$emit('close')">
          返回业务工作台
        </el-button>
      </div>
    </div>

    <div class="bs-kpis">
      <div class="bs-kpi-box">
        <div class="label">在线机台</div>
        <div class="val" style="color: #67c23a;">
          {{ ov?.machine_counts?.online ?? '--' }} / {{ ov?.machine_counts?.total ?? '--' }}
        </div>
      </div>
      <div class="bs-kpi-box">
        <div class="label">故障停机</div>
        <div class="val" :style="{ color: (ov?.machine_counts?.fault || 0) > 0 ? '#f56c6c' : '#e5eaf3' }">
          {{ ov?.machine_counts?.fault ?? 0 }}
        </div>
      </div>
      <div class="bs-kpi-box">
        <div class="label">预计全部了机</div>
        <div class="val">{{ sol ? minToClock(sol.cmax, true) : '--' }}</div>
      </div>
      <div class="bs-kpi-box">
        <div class="label">预估总电费</div>
        <div class="val" style="color: #e6a23c;">{{ sol ? `¥${sol.estimated_cost_rmb}` : '--' }}</div>
      </div>
      <div class="bs-kpi-box">
        <div class="label">派工进度 / 综合良率</div>
        <div class="val" style="color: #409eff;">
          {{ progressPct }}%{{ yieldRateText ? ` · ${yieldRateText}` : '' }}
        </div>
      </div>
    </div>

    <div class="bs-content-grid">
      <div class="bs-panel-box">
        <div style="font-size: 14px; font-weight: 600; margin-bottom: 12px; color: #cfd8e8;">
          机台运行状态矩阵
        </div>
        <div class="bs-machines">
          <div
            v-for="m in ov?.machines || []"
            :key="m.machine_id"
            class="bs-machine-tile"
            :class="{ fault: m.status === 'FAULT' }"
          >
            <div style="display: flex; justify-content: space-between; align-items: center;">
              <strong>{{ m.code }} · {{ m.machine_type }}</strong>
              <el-tag :type="m.status === 'FAULT' ? 'danger' : 'success'" size="small" effect="dark">
                {{ m.status === 'FAULT' ? '故障' : '在线' }}
              </el-tag>
            </div>
            <div style="font-size: 12px; color: #9bb0cf; margin-top: 6px;">
              {{ m.zone }} · 空转 {{ m.idle_power }} kW
            </div>
          </div>
        </div>
      </div>

      <div class="bs-panel-box">
        <div style="font-size: 14px; font-weight: 600; margin-bottom: 12px; color: #cfd8e8;">
          实时现场执行日志
        </div>
        <div style="max-height: 440px; overflow-y: auto;">
          <div
            v-for="log in (ov?.recent_logs || []).slice(0, 12)"
            :key="log.log_id"
            class="bs-log-row"
            :style="{ borderLeftColor: log.level === 'ERROR' ? '#f56c6c' : log.level === 'WARN' ? '#e6a23c' : '#409eff' }"
          >
            <div style="font-size: 11px; color: #9bb0cf;">{{ log.created_at }} · {{ log.category }}</div>
            <div style="margin-top: 2px;">{{ log.message }}</div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { minToClock, refreshOverview, store } from '../store'

const emit = defineEmits(['close'])
const clock = ref('--:--:--')
let clockTimer = null
let dataTimer = null

const ov = computed(() => store.overview)
const sol = computed(() => ov.value?.published_run?.active_solution || null)
const progressPct = computed(() => {
  const dc = ov.value?.dispatch_counts
  if (!dc || !dc.machine_total) return 0
  return Math.round((dc.machine_done / dc.machine_total) * 100)
})
const yieldRateText = computed(() => {
  const rate = ov.value?.yield_summary?.yield_rate_pct
  return rate !== null && rate !== undefined ? `${rate}%` : ''
})

function onKeydown(e) {
  if (e.key === 'Escape') emit('close')
}

onMounted(() => {
  const tick = () => { clock.value = new Date().toTimeString().slice(0, 8) }
  tick()
  clockTimer = setInterval(tick, 1000)
  refreshOverview().catch(() => {})
  dataTimer = setInterval(() => refreshOverview().catch(() => {}), 8000)
  window.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  if (clockTimer) clearInterval(clockTimer)
  if (dataTimer) clearInterval(dataTimer)
  window.removeEventListener('keydown', onKeydown)
})
</script>
