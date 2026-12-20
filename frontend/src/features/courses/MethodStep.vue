<script setup>
import { computed, ref, watch } from 'vue'

const props = defineProps({
  hash: { type: String, required: true },
})

const method = ref('baseline')

const docIds = computed(() => {
  const query = props.hash.split('?')[1] || ''
  const docs = new URLSearchParams(query).get('docs') || ''
  return docs
    .split(',')
    .map((id) => Number(id))
    .filter((id) => Number.isInteger(id) && id > 0)
})

watch(
  docIds,
  (ids) => {
    if (!ids.length) location.hash = '#/create'
  },
  { immediate: true },
)

function goBack() {
  location.hash = '#/create'
}

function goNext() {
  const first = docIds.value[0]
  const docs = docIds.value.join(',')
  location.hash = `#/create/chunks/${first}?docs=${docs}&method=${method.value}`
}
</script>

<template>
  <div class="card">
    <h2>Метод деления на фрагменты</h2>
    <p class="hint">Выбрано документов: {{ docIds.length }}</p>

    <label>
      <input v-model="method" type="radio" value="baseline" />
      По заголовкам и лимиту слов
    </label>
    <p class="hint">Текущий способ нарезки в приложении.</p>

    <div class="row end" style="margin-top: 1rem">
      <button type="button" @click="goBack">Назад</button>
      <button class="primary" type="button" :disabled="!docIds.length" @click="goNext">
        Далее
      </button>
    </div>
  </div>
</template>