<script setup>
import { computed, ref } from 'vue'
import { deleteDocument, processDocument } from '../../shared/api.js'
import { filterByFileName } from '../../shared/filterDocs.js'
import { useDocumentsStore } from '../../stores/documents.js'
import { useUiStore } from '../../stores/ui.js'
import { refreshAll } from '../../stores/refreshAll.js'

const docs = useDocumentsStore()
const ui = useUiStore()
const searchQuery = ref('')

const filteredDocs = computed(() => filterByFileName(docs.documents, searchQuery.value))

const STATUS_LABELS = {
  UPLOADED: 'Загружен',
  PROCESSING: 'Обработка',
  PROCESSED: 'Обработан',
  FAILED: 'Ошибка',
}

function sizeKb(bytes) {
  return bytes ? `${Math.round(bytes / 1024)} КБ` : '—'
}

function when(iso) {
  return new Date(iso).toLocaleString('ru-RU')
}

function processLabel(doc) {
  if (doc.status === 'FAILED') return 'Повторить'
  if (doc.status === 'PROCESSED') return 'Обработать заново'
  return 'Обработать'
}

function openChunks(doc) {
  location.hash = `#/documents/${doc.id}/chunks`
}

function goCourses() {
  location.hash = '#/courses'
}

async function run(action) {
  try {
    await action()
  } catch (e) {
    ui.setLoadError(e.message)
  }
  await refreshAll()
}

function process(doc) {
  return run(() => processDocument(doc.id))
}

const pending = computed(() =>
  docs.documents.filter((d) => d.status === 'UPLOADED' || d.status === 'FAILED'),
)

async function processAll() {
  for (const doc of pending.value) {
    try {
      await processDocument(doc.id)
    } catch (e) {
      ui.setLoadError(`«${doc.file_name}»: ${e.message}`)
    }
  }
  await refreshAll()
}

function remove(doc) {
  const n = Number(doc.courses_count) || 0
  let msg = `Удалить «${doc.file_name}»?`
  if (n === 1) {
    msg += '\n\nДокумент используется в 1 курсе: связь уйдёт; если это был последний файл курса, курс тоже удалится.'
  } else if (n > 1) {
    msg += `\n\nДокумент используется в ${n} курсах: связи уйдут; курс удалится только если этот файл был в нём последним.`
  }
  if (!confirm(msg)) return
  return run(() => deleteDocument(doc.id))
}
</script>

<template>
  <div class="card">
    <h2>Загруженные документы</h2>

    <p v-if="!docs.documents.length" class="hint">Пока ничего не загружено.</p>

    <template v-else>
      <input
        v-model="searchQuery"
        class="doc-search"
        type="search"
        placeholder="Поиск по названию…"
        aria-label="Поиск документов по названию"
      />

      <p v-if="pending.length > 1">
        <button class="primary" @click="processAll">Обработать все ({{ pending.length }})</button>
      </p>

      <p v-if="searchQuery.trim() && !filteredDocs.length" class="hint">Ничего не найдено.</p>

      <table v-else-if="filteredDocs.length">
        <thead>
          <tr>
            <th>Файл</th>
            <th>Размер</th>
            <th>Статус</th>
            <th>Символов</th>
            <th>Фрагментов</th>
            <th>Курсы</th>
            <th>Когда</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="doc in filteredDocs" :key="doc.id">
            <td class="fname" :title="doc.file_name">
              {{ doc.file_name }}
              <div v-if="doc.error_message" class="hint">{{ doc.error_message }}</div>
            </td>
            <td>{{ sizeKb(doc.file_size) }}</td>
            <td><span class="status" :class="doc.status">{{ STATUS_LABELS[doc.status] }}</span></td>
            <td>{{ doc.text_length || '—' }}</td>
            <td>{{ doc.chunks_count || '—' }}</td>
            <td>
              <a
                v-if="doc.courses_count"
                href="#/courses"
                @click.prevent="goCourses"
              >{{ doc.courses_count }}</a>
              <template v-else>0</template>
            </td>
            <td>{{ when(doc.created_at) }}</td>
            <td class="actions">
              <button
                class="primary"
                :disabled="doc.status === 'PROCESSING'"
                @click="process(doc)"
              >{{ doc.status === 'PROCESSING' ? 'Обработка…' : processLabel(doc) }}</button>
              <button v-if="doc.text_length" @click="docs.select(doc, 'text')">Текст</button>
              <button v-if="doc.chunks_count" @click="openChunks(doc)">Фрагменты</button>
              <button @click="docs.select(doc, 'log')">Журнал</button>
              <button :disabled="doc.status === 'PROCESSING'" @click="remove(doc)">Удалить</button>
            </td>
          </tr>
        </tbody>
      </table>
    </template>
  </div>
</template>
