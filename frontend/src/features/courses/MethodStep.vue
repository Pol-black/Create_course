<script setup>
import { computed, ref, watch } from 'vue'
import { jsonRequest, request } from '../../shared/api.js'

const props = defineProps({
  hash: { type: String, required: true },
})

const method = ref('baseline')
const busy = ref(false)
const error = ref('')

const query = computed(() => new URLSearchParams(props.hash.split('?')[1] || ''))

const docIds = computed(() => {
  const docs = query.value.get('docs') || ''
  return docs
    .split(',')
    .map((id) => Number(id))
    .filter((id) => Number.isInteger(id) && id > 0)
})

const existingSets = computed(() =>
  (query.value.get('sets') || '')
    .split(',')
    .map((id) => Number(id))
    .filter((id) => Number.isInteger(id) && id > 0),
)

const previousMethod = computed(() => query.value.get('method') || '')

watch(
  previousMethod,
  (value) => {
    if (value === 'baseline' || value === 'document_based' || value === 'llm_based') method.value = value
  },
  { immediate: true },
)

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

function chunksUrl(setIds) {
  const first = docIds.value[0]
  const docs = docIds.value.join(',')
  return `#/create/chunks/${first}?docs=${docs}&method=${method.value}&sets=${setIds.join(',')}`
}

async function goNext() {
  error.value = ''
  const reusable = existingSets.value.length === docIds.value.length
    && (!previousMethod.value || previousMethod.value === method.value)

  if (reusable) {
    location.hash = chunksUrl(existingSets.value)
    return
  }

  if (existingSets.value.length && previousMethod.value && previousMethod.value !== method.value) {
    if (!confirm('Метод изменён. Ручные правки фрагментов текущего создания курса будут заменены. Продолжить?')) {
      return
    }
  }

  busy.value = true
  try {
    const result = await request(
      '/documents/chunk-sets',
      jsonRequest('POST', { document_ids: docIds.value, method: method.value }),
    )
    const byDoc = new Map(result.sets.map((item) => [item.document_id, item.chunk_set_id]))
    const setIds = docIds.value.map((id) => byDoc.get(id))
    if (setIds.some((id) => !id)) {
      error.value = 'Сервер не вернул наборы фрагментов для всех документов'
      return
    }
    location.hash = chunksUrl(setIds)
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="card">
    <h2>Метод деления на фрагменты</h2>
    <p class="hint">Выбрано документов: {{ docIds.length }}</p>

    <div v-if="error" class="alert error">{{ error }}</div>

    <label>
      <input v-model="method" type="radio" value="baseline" :disabled="busy" />
      По заголовкам и лимиту слов
    </label>
    <p class="hint">Текущий способ нарезки в приложении.</p>

    <label>
      <input v-model="method" type="radio" value="document_based" :disabled="busy" />
      По структуре документа
    </label>
    <p class="hint">Делит текст по заголовкам и разделам. Длинный раздел делится по абзацам.</p>

    <label>
      <input v-model="method" type="radio" value="llm_based" :disabled="busy" />
      С помощью LLM
    </label>
    <p class="hint">Модель объединяет соседние абзацы одной темы. Текст фрагментов берётся из документа.</p>

    <div class="row end" style="margin-top: 1rem">
      <button type="button" :disabled="busy" @click="goBack">Назад</button>
      <button class="primary" type="button" :disabled="busy || !docIds.length" @click="goNext">
        {{ busy ? 'Делим на фрагменты…' : 'Далее' }}
      </button>
    </div>
  </div>
</template>