<template>
  <el-dialog
    :model-value="modelValue"
    title="随工流转卡预览"
    width="740px"
    :close-on-click-modal="false"
    append-to-body
    @update:model-value="$emit('update:modelValue', $event)"
    @open="loadCard"
  >
    <div v-loading="loading" class="tc-sheet-wrap">
      <div v-if="card" class="tc-sheet">
        <div class="tc-head">
          <div>
            <div class="tc-plant">{{ card.settings?.plant_name || '纺织智能排产车间' }} · 随工流转卡</div>
            <div class="tc-order-code">{{ card.order.order_code }}</div>
            <div class="tc-meta-grid">
              <div><span class="tc-k">款号：</span>{{ card.order.style_code || '-' }}</div>
              <div><span class="tc-k">面料：</span>{{ card.order.fabric_name || '-' }}</div>
              <div><span class="tc-k">计划批量：</span>{{ card.order.batch_meters }} 米</div>
              <div>
                <span class="tc-k">色系：</span>
                <span style="display:inline-flex;align-items:center;gap:4px;">
                  <MesIcon name="swatch" :size="12" :color-group="card.order.color_group" />
                  {{ colorGroupMeta(card.order.color_group).text }}
                </span>
              </div>
              <div><span class="tc-k">物料齐套：</span>{{ materialTagMeta(card.order.material_status).text }}</div>
              <div><span class="tc-k">交期要求：</span>{{ minToClock(card.order.due_date, true) }}</div>
            </div>
          </div>
          <div class="tc-qr-box">
            <div class="tc-qr-svg" v-html="qrSvg"></div>
            <div class="tc-qr-caption">扫码报工 / 核验</div>
          </div>
        </div>

        <table class="tc-table">
          <thead>
            <tr>
              <th style="width: 52px;">工序</th>
              <th style="width: 96px;">工序阶段</th>
              <th style="width: 120px;">指定机台</th>
              <th style="width: 108px;">计划时段</th>
              <th style="width: 68px;">实产(m)</th>
              <th style="width: 68px;">良品(m)</th>
              <th style="width: 68px;">疵品(m)</th>
              <th style="width: 72px;">签字</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in displayRows" :key="row.op_index">
              <td class="c">OP{{ row.op_index }}</td>
              <td>{{ row.stage_name }}</td>
              <td>{{ row.resource_name }}</td>
              <td class="c">{{ row.clock_range }}</td>
              <td class="r">{{ row.actual_text }}</td>
              <td class="r">{{ row.good_text }}</td>
              <td class="r">{{ row.defect_text }}</td>
              <td class="c"></td>
            </tr>
          </tbody>
        </table>

        <div class="tc-foot">
          <span>二维码载荷：{{ card.qr_payload }}</span>
          <span>制卡时间：{{ card.generated_at }}</span>
        </div>
      </div>
    </div>

    <template #footer>
      <el-button size="small" @click="$emit('update:modelValue', false)">关闭</el-button>
      <el-button size="small" type="primary" :icon="Printer" :disabled="!card" @click="printCard">
        打印流转卡
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref } from 'vue'
import QRCode from 'qrcode'
import { ElMessage } from 'element-plus'
import { Printer } from '@element-plus/icons-vue'
import { api } from '../api'
import { colorGroupMeta, materialTagMeta, minToClock } from '../store'
import MesIcon from './MesIcon.vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  orderId: { type: Number, default: null },
})

defineEmits(['update:modelValue'])

const loading = ref(false)
const card = ref(null)
const qrSvg = ref('')

const displayRows = computed(() => {
  if (!card.value) return []
  const tasks = card.value.tasks || []
  const taskByOp = new Map(tasks.map((t) => [Number(t.op_index), t]))
  const ops = card.value.order?.operations || []
  if (ops.length) {
    return ops.map((op) => {
      const t = taskByOp.get(Number(op.op_index))
      const done = t && t.status === 'DONE'
      return {
        op_index: op.op_index,
        stage_name: t?.stage_name || op.stage_name,
        resource_name: t?.resource_name || '待排产分配',
        clock_range: t ? `${minToClock(t.planned_start)}~${minToClock(t.planned_end)}` : '-',
        actual_text: done ? `${Number(t.actual_meters || 0).toFixed(0)}` : '',
        good_text: done ? `${Number(t.good_meters || 0).toFixed(0)}` : '',
        defect_text: done ? `${Number(t.defect_meters || 0).toFixed(0)}` : '',
      }
    })
  }
  return tasks.map((t) => ({
    op_index: t.op_index,
    stage_name: t.stage_name,
    resource_name: t.resource_name,
    clock_range: `${minToClock(t.planned_start)}~${minToClock(t.planned_end)}`,
    actual_text: t.status === 'DONE' ? `${Number(t.actual_meters || 0).toFixed(0)}` : '',
    good_text: t.status === 'DONE' ? `${Number(t.good_meters || 0).toFixed(0)}` : '',
    defect_text: t.status === 'DONE' ? `${Number(t.defect_meters || 0).toFixed(0)}` : '',
  }))
})

async function loadCard() {
  if (!props.orderId) return
  loading.value = true
  card.value = null
  qrSvg.value = ''
  try {
    const data = await api.getOrderTravelerCard(props.orderId)
    card.value = data
    qrSvg.value = await QRCode.toString(data.qr_payload, {
      type: 'svg',
      margin: 1,
      width: 108,
      color: { dark: '#1d2d3e', light: '#ffffff' },
    })
  } catch (e) {
    ElMessage.error(`加载流转卡失败：${e.message}`)
  } finally {
    loading.value = false
  }
}

function escapeHtml(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function printCard() {
  if (!card.value) return
  const o = card.value.order
  const rowsHtml = displayRows.value
    .map(
      (r) => `
      <tr>
        <td style="text-align:center;">OP${escapeHtml(r.op_index)}</td>
        <td>${escapeHtml(r.stage_name)}</td>
        <td>${escapeHtml(r.resource_name)}</td>
        <td style="text-align:center;">${escapeHtml(r.clock_range)}</td>
        <td style="text-align:right;">${escapeHtml(r.actual_text)}</td>
        <td style="text-align:right;">${escapeHtml(r.good_text)}</td>
        <td style="text-align:right;">${escapeHtml(r.defect_text)}</td>
        <td></td>
      </tr>`
    )
    .join('')

  const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>随工流转卡 - ${escapeHtml(o.order_code)}</title>
<style>
  body { font-family: "Microsoft YaHei", "PingFang SC", Arial, sans-serif; color: #111; margin: 16mm 14mm; font-size: 12px; }
  .head { display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 1.5px solid #111; padding-bottom: 10px; margin-bottom: 12px; gap: 16px; }
  .plant { font-size: 13px; color: #333; margin-bottom: 4px; }
  .code { font-size: 20px; font-weight: 700; margin-bottom: 8px; }
  .meta { display: grid; grid-template-columns: repeat(3, auto); gap: 4px 18px; }
  .qr { text-align: center; }
  .qr-cap { font-size: 11px; color: #444; margin-top: 2px; }
  table { width: 100%; border-collapse: collapse; margin-top: 8px; }
  th, td { border: 1px solid #333; padding: 7px 6px; font-size: 12px; }
  th { background: #f2f2f2; font-weight: 600; }
  .foot { display: flex; justify-content: space-between; margin-top: 12px; font-size: 11px; color: #555; }
  @media print { body { margin: 8mm; } }
</style>
</head>
<body>
  <div class="head">
    <div>
      <div class="plant">${escapeHtml(card.value.settings?.plant_name || '纺织智能排产车间')} · 随工流转卡</div>
      <div class="code">${escapeHtml(o.order_code)}</div>
      <div class="meta">
        <div>款号：${escapeHtml(o.style_code || '-')}</div>
        <div>面料：${escapeHtml(o.fabric_name || '-')}</div>
        <div>批量：${escapeHtml(o.batch_meters)} 米</div>
        <div>色系：${escapeHtml(colorGroupMeta(o.color_group).text)}</div>
        <div>齐套：${escapeHtml(materialTagMeta(o.material_status).text)}</div>
        <div>交期：${escapeHtml(minToClock(o.due_date, true))}</div>
      </div>
    </div>
    <div class="qr">
      ${qrSvg.value}
      <div class="qr-cap">扫码报工 / 核验</div>
    </div>
  </div>
  <table>
    <thead>
      <tr>
        <th style="width:52px;">工序</th>
        <th style="width:96px;">工序阶段</th>
        <th>指定机台</th>
        <th style="width:110px;">计划时段</th>
        <th style="width:68px;">实产(m)</th>
        <th style="width:68px;">良品(m)</th>
        <th style="width:68px;">疵品(m)</th>
        <th style="width:72px;">操作签字</th>
      </tr>
    </thead>
    <tbody>${rowsHtml}</tbody>
  </table>
  <div class="foot">
    <span>载荷：${escapeHtml(card.value.qr_payload)}</span>
    <span>制卡：${escapeHtml(card.value.generated_at)}</span>
  </div>
</body>
</html>`

  const win = window.open('', '_blank', 'width=840,height=620')
  if (!win) {
    ElMessage.warning('浏览器阻止了打印弹窗，请允许本站弹出窗口')
    return
  }
  win.document.open()
  win.document.write(html)
  win.document.close()
  win.focus()
  setTimeout(() => {
    win.print()
  }, 250)
}
</script>
