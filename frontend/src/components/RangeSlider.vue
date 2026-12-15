<script setup lang="ts">
import { computed, ref, watch } from 'vue'

const props = defineProps<{
  label: string
  value: number
  maximum: number
  disabled?: boolean
  valueText?: string
}>()
const emit = defineEmits<{ commit: [value: number] }>()
const draft = ref<number | null>(null)
const value = computed(() => draft.value ?? props.value)
const fill = computed(() => `${props.maximum > 0 ? 100 * value.value / props.maximum : 0}%`)

watch(() => props.disabled, disabled => {
  if (disabled) draft.value = null
})

function read(event: Event) {
  return Number((event.target as HTMLInputElement).value)
}

function commit(event: Event) {
  emit('commit', read(event))
  draft.value = null
}
</script>

<template>
  <input
    class="range"
    type="range"
    min="0"
    :max="maximum"
    :value="value"
    :aria-label="label"
    :aria-valuetext="draft === null ? valueText : undefined"
    :disabled="disabled"
    :style="{ '--range-fill': fill }"
    @input="draft = read($event)"
    @change="commit"
    @blur="draft = null"
  />
</template>
