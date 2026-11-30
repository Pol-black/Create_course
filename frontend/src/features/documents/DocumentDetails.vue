<script setup>
import { computed, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { getDocumentText, getLog } from '../../shared/api.js'
import { useChunksStore } from '../../stores/chunks.js'
import { useDocumentsStore } from '../../stores/documents.js'

const docs = useDocumentsStore()
const chunksStore = useChunksStore()
const { chunks } = storeToRefs(chunksStore)

const current = ref(docs.selected.tab || 'text')
const text = ref('')
const log = ref([])
const error = ref('')

const chunksError = computed(() => (current.value === 'chunks' ? chunksStore.error : ''))

async function load() {
  const doc = docs.selectedDoc
  if (!doc) return
  error.value = ''
  try {
    if (current.value === 'text') {
      text.value = doc.text_length ? (await getDocumentText(doc.id)).text : ''
    } else if (current.value === 'chunks') {
      await chunksStore.load(doc.id)
    } else {
      log.value = await getLog(doc.id)
    }
  } catch (e) {
    error.value = e.message
  }
}

watch(() => docs.selected.tab, (t) => { current.value = t })
watch(() => [docs.selectedDoc?.id, docs.version, current.value], load, { immediate: true })

function pages(c) {
  if (!c.page_from) return ''
  return c.page_from === c.page_to ? `стр. ${c.page_from}` : `стр. ${c.page_from}–${c.page_to}`
}
</script>

<template>
  <div v-if="docs.selectedDoc" class="card">
    <h2>{{ docs.selectedDoc.file_name }}</h2>
    <div class="tabs">
      <button :class="{ active: current === 'text' }" @click="current = 'text'">Текст</button>
      <button :class="{ active: current === 'chunks' }" @click="current = 'chunks'">Фрагменты</button>
      <button :class="{ active: current === 'log' }" @click="current = 'log'">Журнал</button>
    </div>

    <div v-if="error || chunksError" class="alert error">{{ error || chunksError }}</div>

    <pre v-else-if="current === 'text'" class="text-preview">{{ text || 'Текста нет.' }}</pre>

    <div v-else-if="current === 'chunks'">
      <p class="row">
        <a
          class="button-link"
          :href="`#/documents/${docs.selectedDoc.id}/chunks`"
        >Открыть редактор фрагментов</a>
      </p>
      <p v-if="!chunks.length" class="hint">Фрагментов нет.</p>
      <div v-for="c in chunks" :key="c.id" class="chunk">
        <div class="chunk-meta">
          #{{ c.position + 1 }}
          <span v-if="c.heading"> — {{ c.heading }}</span>
          <span v-if="pages(c)" class="hint"> {{ pages(c) }}</span>
        </div>
        <pre class="text-preview">{{ c.text }}</pre>
      </div>
    </div>

    <div v-else>
      <p v-if="!log.length" class="hint">Записей в журнале нет.</p>
      <table v-else>
        <thead>
          <tr><th>Этап</th><th>Уровень</th><th>Сообщение</th><th>мс</th><th>Когда</th></tr>
        </thead>
        <tbody>
          <tr v-for="row in log" :key="row.id">
            <td>{{ row.stage }}</td>
            <td>{{ row.level }}</td>
            <td>{{ row.message }}</td>
            <td>{{ row.duration_ms ?? '—' }}</td>
            <td>{{ new Date(row.created_at).toLocaleString('ru-RU') }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
