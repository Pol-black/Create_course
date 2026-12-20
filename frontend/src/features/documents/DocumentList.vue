<script setup>
import { computed, ref, watch } from 'vue'
import { deleteDocument, generateCourseFrom, processDocument } from '../../shared/api.js'
import { MAX_DOCUMENTS_PER_COURSE } from '../../shared/constants.js'
import { filterByFileName } from '../../shared/filterDocs.js'
import { pageItems } from '../../shared/pagination.js'
import PaginationBar from '../../shared/PaginationBar.vue'
import { useDocumentsStore } from '../../stores/documents.js'
import { useUiStore } from '../../stores/ui.js'
import { refreshAll } from '../../stores/refreshAll.js'

const props = defineProps({
  createMode: { type: Boolean, default: false },
})

const docs = useDocumentsStore()
const ui = useUiStore()
const searchQuery = ref('')
const page = ref(1)
const selected = ref(new Set())
const busy = ref(false)
const createError = ref('')
const conflictOpen = ref(false)

const filteredDocs = computed(() => filterByFileName(docs.documents, searchQuery.value))

const paged = computed(() => pageItems(filteredDocs.value, page.value))

const processedDocs = computed(() =>
  docs.documents.filter((d) => d.status === 'PROCESSED' && d.chunks_count),
)

const selectedIds = computed(() =>
  docs.documents.filter((d) => selected.value.has(d.id)).map((d) => d.id),
)

const selectedCount = computed(() => selectedIds.value.length)
const tooMany = computed(() => selectedCount.value > MAX_DOCUMENTS_PER_COURSE)
const canSubmit = computed(
  () => props.createMode && selectedCount.value >= 1 && !tooMany.value && !busy.value,
)

watch(searchQuery, () => {
  page.value = 1
})

watch(
  () => paged.value.page,
  (safe) => {
    if (safe !== page.value) page.value = safe
  },
)

watch(
  () => props.createMode,
  (on) => {
    if (!on) {
      selected.value = new Set()
      createError.value = ''
      conflictOpen.value = false
      busy.value = false
    }
  },
)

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

function isSelectable(doc) {
  return doc.status === 'PROCESSED' && !!doc.chunks_count
}

function toggle(doc) {
  if (!props.createMode || !isSelectable(doc) || busy.value) return
  const next = new Set(selected.value)
  if (next.has(doc.id)) next.delete(doc.id)
  else next.add(doc.id)
  selected.value = next
}

function selectAllProcessed() {
  selected.value = new Set(processedDocs.value.map((d) => d.id))
}

function clearSelection() {
  selected.value = new Set()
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

async function submit(flags = {}) {
  createError.value = ''
  conflictOpen.value = false
  busy.value = true
  try {
    await docs.refresh()
    const alive = new Set(docs.documents.map((d) => d.id))
    const ids = selectedIds.value.filter((id) => alive.has(id))
    if (!ids.length) {
      createError.value = 'Выбранные документы больше недоступны. Обновите выбор.'
      selected.value = new Set()
      return
    }
    if (ids.length > MAX_DOCUMENTS_PER_COURSE) {
      createError.value = `В один курс можно взять не больше ${MAX_DOCUMENTS_PER_COURSE} документов.`
      return
    }
    const course = await generateCourseFrom(ids, flags)
    await refreshAll()
    location.hash = `#/courses/${course.id}`
  } catch (e) {
    if (e.code === 'course_exists') {
      conflictOpen.value = true
      createError.value = e.message
    } else {
      createError.value = e.message
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="card">
    <h2>{{ createMode ? 'Выбор документов для курса' : 'Загруженные документы' }}</h2>

    <p v-if="!docs.documents.length" class="hint">Пока ничего не загружено.</p>

    <template v-else>
      <div v-if="createMode && createError" class="alert error">{{ createError }}</div>

      <div v-if="createMode && conflictOpen" class="alert">
        <strong>Курс из этих документов уже есть.</strong>
        Заменить его (правки и версии прежнего курса будут удалены) или создать ещё один?
        <div class="actions" style="margin-top: 0.75rem">
          <button class="primary" type="button" :disabled="busy" @click="submit({ replace: true })">
            Заменить
          </button>
          <button type="button" :disabled="busy" @click="submit({ allowDuplicate: true })">
            Создать ещё один
          </button>
          <button type="button" :disabled="busy" @click="conflictOpen = false; createError = ''">
            Отмена
          </button>
        </div>
      </div>

      <input
        v-model="searchQuery"
        class="doc-search"
        type="search"
        placeholder="Поиск по названию…"
        aria-label="Поиск документов по названию"
      />

      <div
        v-if="createMode"
        class="row"
        style="margin-bottom: 0.75rem; gap: 0.5rem; flex-wrap: wrap"
      >
        <button type="button" :disabled="busy || !processedDocs.length" @click="selectAllProcessed">
          Выбрать все обработанные
        </button>
        <button type="button" :disabled="busy || !selectedCount" @click="clearSelection">Снять выбор</button>
        <span class="hint">
          Выбрано {{ selectedCount }} из {{ processedDocs.length }}
          (лимит {{ MAX_DOCUMENTS_PER_COURSE }})
        </span>
      </div>
      <p v-if="createMode && tooMany" class="hint">
        Снимите лишние: в курс нельзя взять больше {{ MAX_DOCUMENTS_PER_COURSE }} файлов.
      </p>
      <p v-if="createMode && !processedDocs.length" class="hint">
        Нет обработанных документов с фрагментами. Сначала нажмите «Обработать».
      </p>

      <p v-if="!createMode && pending.length > 1">
        <button class="primary" @click="processAll">Обработать все ({{ pending.length }})</button>
      </p>
      <p v-else-if="createMode && pending.length > 1">
        <button type="button" :disabled="busy" @click="processAll">Обработать все ({{ pending.length }})</button>
      </p>

      <p v-if="searchQuery.trim() && !filteredDocs.length" class="hint">Ничего не найдено.</p>

      <template v-else-if="filteredDocs.length">
        <table>
          <thead>
            <tr>
              <th v-if="createMode"></th>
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
            <tr
              v-for="doc in paged.items"
              :key="doc.id"
              :class="{ muted: createMode && !isSelectable(doc) }"
            >
              <td v-if="createMode">
                <input
                  type="checkbox"
                  :checked="selected.has(doc.id)"
                  :disabled="busy || !isSelectable(doc)"
                  @change="toggle(doc)"
                />
              </td>
              <td class="fname" :title="doc.file_name">
                {{ doc.file_name }}
                <div v-if="doc.error_message" class="hint">{{ doc.error_message }}</div>
                <div v-else-if="createMode && !isSelectable(doc)" class="hint">
                  Сначала обработайте файл
                </div>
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
                  :disabled="doc.status === 'PROCESSING' || busy"
                  @click="process(doc)"
                >{{ doc.status === 'PROCESSING' ? 'Обработка…' : processLabel(doc) }}</button>
                <button v-if="doc.text_length" :disabled="busy" @click="docs.select(doc, 'text')">Текст</button>
                <button v-if="doc.chunks_count" :disabled="busy" @click="openChunks(doc)">Фрагменты</button>
                <button :disabled="busy" @click="docs.select(doc, 'log')">Журнал</button>
                <button :disabled="doc.status === 'PROCESSING' || busy" @click="remove(doc)">Удалить</button>
              </td>
            </tr>
          </tbody>
        </table>

        <PaginationBar
          :page="paged.page"
          :page-count="paged.pageCount"
          @update:page="page = $event"
        />
      </template>

      <div v-if="createMode" class="row end" style="margin-top: 1rem">
        <button type="button" :disabled="busy" @click="goCourses">Отмена</button>
        <button class="primary" type="button" :disabled="!canSubmit" @click="submit()">
          {{ busy ? 'Создаём…' : 'Создать курс' }}
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.muted {
  opacity: 0.55;
}
.muted .fname {
  color: inherit;
}
</style>
