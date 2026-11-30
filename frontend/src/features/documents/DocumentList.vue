<script setup>
import { computed } from 'vue'
import { deleteDocument, generateCourseFrom, processDocument } from '../../shared/api.js'
import { useDocumentsStore } from '../../stores/documents.js'
import { useCoursesStore } from '../../stores/courses.js'
import { useUiStore } from '../../stores/ui.js'
import { refreshAll } from '../../stores/refreshAll.js'

const docs = useDocumentsStore()
const coursesStore = useCoursesStore()
const ui = useUiStore()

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

function openCourse(id) {
  location.hash = `#/courses/${id}`
}

function openChunks(doc) {
  location.hash = `#/documents/${doc.id}/chunks`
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

const MAX_DOCS = 10
const ready = computed(() => docs.documents.filter((d) => d.status === 'PROCESSED' && d.chunks_count))
const skipped = computed(() => docs.documents.filter((d) => !ready.value.includes(d)))
const sameSet = (a, b) => a.length === b.length && a.every((id) => b.includes(id))
const existing = computed(() => {
  const ids = ready.value.map((d) => d.id)
  return coursesStore.courses.find((c) => sameSet(c.document_ids || [], ids))
})
const tooMany = computed(() => ready.value.length > MAX_DOCS)

async function makeCourse() {
  if (
    existing.value &&
    !confirm(
      'Курс из этого набора документов уже есть. Заменить его новым? Правки и версии прежнего курса будут удалены.',
    )
  ) {
    return
  }
  try {
    const course = await generateCourseFrom(
      ready.value.map((d) => d.id),
      Boolean(existing.value),
    )
    await refreshAll()
    openCourse(course.id)
  } catch (e) {
    ui.setLoadError(e.message)
  }
}

function remove(doc) {
  if (!confirm(`Удалить «${doc.file_name}»?`)) return
  return run(() => deleteDocument(doc.id))
}
</script>

<template>
  <div class="card">
    <h2>Загруженные документы</h2>

    <p v-if="!docs.documents.length" class="hint">Пока ничего не загружено.</p>

    <template v-else>
      <div v-if="ready.length" class="alert">
        <strong>Один курс из всех обработанных документов: {{ ready.length }}.</strong>
        Данные из разных файлов объединяются по темам, у каждого раздела указаны файлы-источники.
        <div class="actions">
          <button class="primary" :disabled="tooMany || existing?.status === 'GENERATING'" @click="makeCourse">
            {{ existing ? 'Создать курс заново (LLM)' : 'Создать курс из всех документов (LLM)' }}
          </button>
          <button v-if="existing" @click="openCourse(existing.id)">Открыть курс</button>
        </div>
        <p v-if="tooMany" class="hint">В один курс можно взять не больше {{ MAX_DOCS }} документов: удалите лишние.</p>
      </div>
      <p v-if="skipped.length && ready.length" class="hint">
        В курс не войдут необработанные документы или документы с ошибкой:
        {{ skipped.map((d) => '«' + d.file_name + '»').join(', ') }}.
      </p>
      <p v-if="pending.length > 1">
        <button class="primary" @click="processAll">Обработать все ({{ pending.length }})</button>
      </p>
    </template>

    <table v-if="docs.documents.length">
      <thead>
        <tr>
          <th>Файл</th>
          <th>Размер</th>
          <th>Статус</th>
          <th>Символов</th>
          <th>Фрагментов</th>
          <th>Когда</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="doc in docs.documents" :key="doc.id">
          <td class="fname" :title="doc.file_name">
            {{ doc.file_name }}
            <div v-if="doc.error_message" class="hint">{{ doc.error_message }}</div>
          </td>
          <td>{{ sizeKb(doc.file_size) }}</td>
          <td><span class="status" :class="doc.status">{{ STATUS_LABELS[doc.status] }}</span></td>
          <td>{{ doc.text_length || '—' }}</td>
          <td>{{ doc.chunks_count || '—' }}</td>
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
  </div>
</template>