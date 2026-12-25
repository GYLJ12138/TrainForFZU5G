<template>
  <!-- 纺织/工厂语义微标：与 Element Plus 1.6px 细线框同粗细、currentColor 继承、零渐变装饰 -->
  <svg
    v-if="name === 'loom'"
    :width="size"
    :height="size"
    viewBox="0 0 16 16"
    fill="none"
    class="mes-icon"
    aria-hidden="true"
  >
    <rect x="1.8" y="3" width="12.4" height="10" rx="1" stroke="currentColor" stroke-width="1.5" />
    <line x1="1.8" y1="6.3" x2="14.2" y2="6.3" stroke="currentColor" stroke-width="1.2" />
    <line x1="5.2" y1="6.3" x2="5.2" y2="13" stroke="currentColor" stroke-width="1.2" />
    <line x1="8" y1="6.3" x2="8" y2="13" stroke="currentColor" stroke-width="1.2" />
    <line x1="10.8" y1="6.3" x2="10.8" y2="13" stroke="currentColor" stroke-width="1.2" />
    <line x1="4.5" y1="9.6" x2="11.5" y2="9.6" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
  </svg>

  <svg
    v-else-if="name === 'agv'"
    :width="size"
    :height="size"
    viewBox="0 0 16 16"
    fill="none"
    class="mes-icon"
    aria-hidden="true"
  >
    <rect x="2" y="5.2" width="12" height="5.6" rx="1.2" stroke="currentColor" stroke-width="1.5" />
    <path d="M5 5.2V3.6C5 3.1 5.4 2.8 5.8 2.8H10.2C10.6 2.8 11 3.1 11 3.6V5.2" stroke="currentColor" stroke-width="1.3" />
    <circle cx="4.8" cy="12.3" r="1.4" stroke="currentColor" stroke-width="1.3" />
    <circle cx="11.2" cy="12.3" r="1.4" stroke="currentColor" stroke-width="1.3" />
    <line x1="5" y1="8" x2="11" y2="8" stroke="currentColor" stroke-width="1.2" />
  </svg>

  <svg
    v-else-if="name === 'swatch'"
    :width="size"
    :height="size"
    viewBox="0 0 16 16"
    fill="none"
    class="mes-icon"
    aria-hidden="true"
  >
    <circle
      cx="8"
      cy="8"
      r="5.6"
      :fill="swatchStyle.bg"
      :stroke="swatchStyle.ring"
      stroke-width="1.4"
    />
    <circle
      cx="8"
      cy="8"
      r="2.6"
      :fill="swatchStyle.inner"
    />
  </svg>

  <svg
    v-else-if="name === 'qr'"
    :width="size"
    :height="size"
    viewBox="0 0 16 16"
    fill="none"
    class="mes-icon"
    aria-hidden="true"
  >
    <rect x="2" y="2" width="4.8" height="4.8" rx="0.5" stroke="currentColor" stroke-width="1.4" />
    <rect x="9.2" y="2" width="4.8" height="4.8" rx="0.5" stroke="currentColor" stroke-width="1.4" />
    <rect x="2" y="9.2" width="4.8" height="4.8" rx="0.5" stroke="currentColor" stroke-width="1.4" />
    <rect x="9.5" y="9.5" width="2" height="2" fill="currentColor" />
    <rect x="12.2" y="12.2" width="2" height="2" fill="currentColor" />
    <rect x="12.2" y="9.5" width="1.8" height="1.8" fill="currentColor" />
    <rect x="9.5" y="12.2" width="1.8" height="1.8" fill="currentColor" />
  </svg>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  name: { type: String, required: true },
  size: { type: [Number, String], default: 14 },
  colorGroup: { type: String, default: 'MEDIUM' },
})

const swatchStyle = computed(() => {
  const cg = String(props.colorGroup || 'MEDIUM').toUpperCase()
  if (cg === 'LIGHT') return { bg: '#FFFFFF', ring: '#556B82', inner: '#DCE5EE' }
  if (cg === 'DARK') return { bg: '#2F4052', ring: '#1D2D3E', inner: '#1D2D3E' }
  return { bg: '#C6D2DF', ring: '#556B82', inner: '#7B90A6' }
})
</script>
