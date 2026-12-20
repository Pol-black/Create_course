<script setup>
import { ref, watch } from 'vue'
import { getDocumentText, getLog } from '../../shared/api.js'
import { useDocumentsStore } from '../../stores/documents.js'

const docs = useDocumentsStore()

const current = ref(docs.selected.tab === 'log' ? 'log' : 'text')
const text = ref('')
const log = ref([])
const error = ref('')

async function load() {
  const doc = docs.selectedDoc
  if (!doc) return
  error.value = ''
  try {
    if (current.value === 'text') {
      text.value = doc.text_length ? (await getDocumentText(doc.id)).text : ''
    } else {
      log.value = await getLog(doc.id)
    }
  } catch (e) {
    error.value = e.message
  }
}

watch(() => docs.selected.tab, (t) => { current.value = t === 'log' ? 'log' : 'text' })
watch(() => [docs.selectedDoc?.id, docs.version, current.value], load, { immediate: true })
</script>

<template>
  <div v-if="docs.selectedDoc" class="card">
    <h2>{{ docs.selectedDoc.file_name }}</h2>
    <div class="tabs">
      <button :class="{ active: current === 'text' }" @click="current = 'text'">Текст</button>
      <button :class="{ active: current === 'log' }" @click="current = 'log'">Журнал</button>
    </div>

    <div v-if="error" class="alert error">{{ error }}</div>

    <pre v-else-if="current === 'text'" class="text-preview">{{ text || 'Текста нет.' }}</pre>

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
