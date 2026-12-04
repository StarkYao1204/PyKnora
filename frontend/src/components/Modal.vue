<script setup lang="ts">
import { onBeforeUnmount, watch } from "vue";

const props = defineProps<{ modelValue: boolean; title?: string }>();
const emit = defineEmits<{ (e: "update:modelValue", value: boolean): void }>();

function close() {
  emit("update:modelValue", false);
}
function onKey(event: KeyboardEvent) {
  if (event.key === "Escape") close();
}
watch(
  () => props.modelValue,
  (open) => {
    if (open) document.addEventListener("keydown", onKey);
    else document.removeEventListener("keydown", onKey);
  },
  { immediate: true },
);
onBeforeUnmount(() => document.removeEventListener("keydown", onKey));
</script>

<template>
  <Teleport to="body">
    <div v-if="modelValue" class="modal-mask" @mousedown.self="close">
      <div class="modal">
        <div class="modal-head">
          <h3>{{ title }}</h3>
          <button class="btn icon ghost" aria-label="关闭" @click="close">✕</button>
        </div>
        <slot />
        <div v-if="$slots.footer" class="modal-foot">
          <slot name="footer" />
        </div>
      </div>
    </div>
  </Teleport>
</template>
