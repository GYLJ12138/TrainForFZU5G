<template>
  <el-dialog
    :model-value="modelValue"
    :title="dialogTitle"
    width="610px"
    :close-on-click-modal="false"
    append-to-body
    @open="resetForm"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <el-form ref="formRef" :model="form" label-width="112px" size="default">
      <el-row :gutter="12">
        <el-col :span="12">
          <el-form-item label="工单编号">
            <el-input
              v-model="form.order_code"
              :disabled="isEdit"
              placeholder="留空自动生成"
            />
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="产品款号">
            <el-input v-model="form.style_code" placeholder="如 COT-TWL-09" />
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="面料名称">
            <el-input v-model="form.fabric_name" placeholder="如 精梳棉斜纹布" />
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="批量 (米)">
            <el-input-number v-model="form.batch_meters" :min="50" :step="50" style="width: 100%;" />
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="工序数量">
            <el-input-number
              v-model="form.num_ops"
              :min="1"
              :max="8"
              :disabled="isEdit"
              style="width: 100%;"
            />
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="交期 (min)">
            <el-input-number
              v-model="form.due_date"
              :min="10"
              :precision="1"
              placeholder="留空自动估算"
              style="width: 100%;"
            />
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="优先级">
            <el-select v-model="form.priority" style="width: 100%;">
              <el-option label="常规 (NORMAL)" value="NORMAL" />
              <el-option label="加急 (URGENT)" value="URGENT" />
              <el-option label="特急 (VIP)" value="VIP" />
            </el-select>
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="染整色系">
            <el-select v-model="form.color_group" style="width: 100%;">
              <el-option label="浅色 / 本白" value="LIGHT" />
              <el-option label="中色" value="MEDIUM" />
              <el-option label="深色 / 靛蓝" value="DARK" />
            </el-select>
          </el-form-item>
        </el-col>
      </el-row>
    </el-form>

    <template #footer>
      <el-button @click="$emit('update:modelValue', false)">取消</el-button>
      <el-button type="primary" :loading="submitting" @click="submit">
        {{ isEdit ? '保存修改' : isRush ? '立即插单' : '创建工单' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  isRush: { type: Boolean, default: false },
  order: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue', 'saved'])

const submitting = ref(false)
const form = reactive({
  order_code: '',
  style_code: '',
  fabric_name: '',
  batch_meters: 600,
  num_ops: 4,
  due_date: undefined,
  priority: 'NORMAL',
  color_group: 'MEDIUM',
})

const isEdit = computed(() => Boolean(props.order))
const dialogTitle = computed(() => {
  if (isEdit.value) return `编辑工单：${props.order.order_code}`
  return props.isRush ? '紧急插单' : '新建生产工单'
})

function resetForm() {
  if (props.order) {
    form.order_code = props.order.order_code
    form.style_code = props.order.style_code
    form.fabric_name = props.order.fabric_name
    form.batch_meters = props.order.batch_meters
    form.num_ops = props.order.op_count
    form.due_date = props.order.due_date
    form.priority = props.order.priority
    form.color_group = props.order.color_group || 'MEDIUM'
  } else {
    form.order_code = ''
    form.style_code = ''
    form.fabric_name = ''
    form.batch_meters = props.isRush ? 350 : 600
    form.num_ops = props.isRush ? 3 : 4
    form.due_date = undefined
    form.priority = props.isRush ? 'URGENT' : 'NORMAL'
    form.color_group = 'MEDIUM'
  }
}

watch(
  () => [props.modelValue, props.isRush, props.order],
  ([val]) => {
    if (val) resetForm()
  }
)

async function submit() {
  submitting.value = true
  try {
    const payload = {
      style_code: form.style_code.trim() || null,
      fabric_name: form.fabric_name.trim() || null,
      batch_meters: form.batch_meters,
      due_date: form.due_date || null,
      priority: form.priority,
      color_group: form.color_group,
    }
    if (isEdit.value) {
      await api.updateOrder(props.order.id, payload)
      ElMessage.success('工单修改已保存至 SQLite')
    } else {
      payload.order_code = form.order_code.trim() || null
      payload.num_ops = form.num_ops
      if (props.isRush) {
        await api.createRushOrder(payload)
        ElMessage.warning('紧急插单已写入待排工单池，请前往 APS 重新排产')
      } else {
        await api.createOrder(payload)
        ElMessage.success('生产工单已创建')
      }
    }
    emit('update:modelValue', false)
    emit('saved')
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    submitting.value = false
  }
}
</script>
