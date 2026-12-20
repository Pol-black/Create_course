<script setup>
import { computed } from 'vue'
import { pageNumbers } from './pagination.js'

const props = defineProps({
  page: { type: Number, required: true },
  pageCount: { type: Number, required: true },
})

const emit = defineEmits(['update:page'])

const visible = computed(() => props.pageCount > 1)
const numbers = computed(() => pageNumbers(props.page, props.pageCount))

function go(n) {
  if (typeof n !== 'number') return
  if (n < 1 || n > props.pageCount || n === props.page) return
  emit('update:page', n)
}
</script>

<template>
  <nav v-if="visible" class="pagination" aria-label="Страницы списка">
    <template v-for="(item, idx) in numbers" :key="`${item}-${idx}`">
      <span v-if="item === '…'" class="pagination-ellipsis" aria-hidden="true">…</span>
      <button
        v-else
        type="button"
        class="pagination-btn"
        :class="{ active: item === page }"
        :aria-current="item === page ? 'page' : undefined"
        @click="go(item)"
      >{{ item }}</button>
    </template>
  </nav>
</template>
