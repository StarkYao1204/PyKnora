<script setup lang="ts">
import { toastState } from "./stores/toast";
</script>

<template>
  <router-view />
  <div class="toasts">
    <div v-for="item in toastState.items" :key="item.id" class="toast" :class="item.kind">
      {{ item.text }}
    </div>
  </div>
</template>
