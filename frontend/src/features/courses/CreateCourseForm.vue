<script setup>
import { computed, onMounted, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { generateCourseFrom } from '../../shared/api.js'
import { MAX_DOCUMENTS_PER_COURSE } from '../../shared/constants.js'
import { filterByFileName } from '../../shared/filterDocs.js'
import { useDocumentsStore } from '../../stores/documents.js'
import { refreshAll } from '../../stores/refreshAll.js'

const docsStore = useDocumentsStore()
const { documents } = storeToRefs(docsStore)

const selected = ref(new Set())
const searchQuery = ref('')
const busy = ref(false)
const error = ref('')
const conflictOpen = ref(false)

const STATUS_LABELS = {
  UPLOADED: 'Загружен',
  PROCESSING: 'Обработка',
  PROCESSED: 'Обработан',
  FAILED: 'Ошибка',
}

const sortedDocs = computed(() =>
  [...documents.value].sort((a, b) => String(b.created_at).localeCompare(String(a.created_at))),
)

const processedDocs = computed(() =>
  sortedDocs.value.filter((d) => d.status === 'PROCESSED' && d.chunks_count),
)

const filteredDocs = computed(() => filterByFileName(sortedDocs.value, searchQuery.value))

const selectedIds = computed(() =>
  sortedDocs.value.filter((d) => selected.value.has(d.id)).map((d) => d.id),
)

const selectedCount = computed(() => selectedIds.value.length)
const tooMany = computed(() => selectedCount.value > MAX_DOCUMENTS_PER_COURSE)
const canSubmit = computed(
  () => selectedCount.value >= 1 && !tooMany.value && !busy.value,
)

function sizeKb(bytes) {
  return bytes ? `${Math.round(bytes / 1024)} КБ` : '—'
}

function when(iso) {
  return iso ? new Date(iso).toLocaleString('ru-RU') : '—'
}

function isSelectable(doc) {
  return doc.status === 'PROCESSED' && !!doc.chunks_count
}

function toggle(doc) {
  if (!isSelectable(doc) || busy.value) return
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

function goDocuments() {
  location.hash = '#/'
}

function goCourses() {
  location.hash = '#/courses'
}

async function submit(flags = {}) {
  error.value = ''
  conflictOpen.value = false
  busy.value = true
  try {
    await docsStore.refresh()
    const alive = new Set(documents.value.map((d) => d.id))
    const ids = selectedIds.value.filter((id) => alive.has(id))
    if (!ids.length) {
      error.value = 'Выбранные документы больше недоступны. Обновите выбор.'
      selected.value = new Set()
      return
    }
    if (ids.length > MAX_DOCUMENTS_PER_COURSE) {
      error.value = `В один курс можно взять не больше ${MAX_DOCUMENTS_PER_COURSE} документов.`
      return
    }
    const course = await generateCourseFrom(ids, flags)
    await refreshAll()
    location.hash = `#/courses/${course.id}`
  } catch (e) {
    if (e.code === 'course_exists') {
      conflictOpen.value = true
      error.value = e.message
    } else {
      error.value = e.message
    }
  } finally {
    busy.value = false
  }
}

onMounted(async () => {
  await docsStore.refresh()
})
</script>

<template>
  <div class="card">
    <div class="row">
      <div>
        <button type="button" class="button-link" @click="goCourses">← К курсам</button>
        <h2>Создать курс</h2>
      </div>
    </div>

    <p class="hint">
      Отметьте обработанные документы. Курс соберётся по выбранным файлам (не больше
      {{ MAX_DOCUMENTS_PER_COURSE }}).
    </p>

    <div v-if="error" class="alert error">{{ error }}</div>

    <div v-if="conflictOpen" class="alert">
      <strong>Курс из этих документов уже есть.</strong>
      Заменить его (правки и версии прежнего курса будут удалены) или создать ещё один?
      <div class="actions" style="margin-top: 0.75rem">
        <button class="primary" type="button" :disabled="busy" @click="submit({ replace: true })">
          Заменить
        </button>
        <button type="button" :disabled="busy" @click="submit({ allowDuplicate: true })">
          Создать ещё один
        </button>
        <button type="button" :disabled="busy" @click="conflictOpen = false; error = ''">
          Отмена
        </button>
      </div>
    </div>

    <template v-if="!sortedDocs.length">
      <p class="hint">Документов пока нет.</p>
      <p><a href="#/" @click.prevent="goDocuments">Перейти к загрузке на странице Документы</a></p>
    </template>

    <template v-else-if="!processedDocs.length">
      <p class="hint">
        Нет обработанных документов с фрагментами.
        Сначала обработайте файлы на странице
        <a href="#/" @click.prevent="goDocuments">Документы</a>.
      </p>
    </template>

    <template v-else>
      <input
        v-model="searchQuery"
        class="doc-search"
        type="search"
        placeholder="Поиск по названию…"
        aria-label="Поиск документов по названию"
      />

      <div class="row" style="margin-bottom: 0.75rem; gap: 0.5rem; flex-wrap: wrap">
        <button type="button" :disabled="busy" @click="selectAllProcessed">Выбрать все обработанные</button>
        <button type="button" :disabled="busy || !selectedCount" @click="clearSelection">Снять выбор</button>
        <span class="hint">
          Выбрано {{ selectedCount }} из {{ processedDocs.length }}
          (лимит {{ MAX_DOCUMENTS_PER_COURSE }})
        </span>
      </div>
      <p v-if="tooMany" class="hint">Снимите лишние: в курс нельзя взять больше {{ MAX_DOCUMENTS_PER_COURSE }} файлов.</p>

      <p v-if="searchQuery.trim() && !filteredDocs.length" class="hint">Ничего не найдено.</p>

      <table v-else>
        <thead>
          <tr>
            <th></th>
            <th>Файл</th>
            <th>Тип</th>
            <th>Размер</th>
            <th>Загружен</th>
            <th>Фрагментов</th>
            <th>Статус</th>
            <th>В курсах</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="doc in filteredDocs"
            :key="doc.id"
            :class="{ muted: !isSelectable(doc) }"
          >
            <td>
              <input
                type="checkbox"
                :checked="selected.has(doc.id)"
                :disabled="busy || !isSelectable(doc)"
                @change="toggle(doc)"
              />
            </td>
            <td class="fname" :title="doc.file_name">
              {{ doc.file_name }}
              <div v-if="!isSelectable(doc)" class="hint">
                Сначала обработайте на странице
                <a href="#/" @click.prevent="goDocuments">Документы</a>
              </div>
            </td>
            <td>{{ doc.file_type || '—' }}</td>
            <td>{{ sizeKb(doc.file_size) }}</td>
            <td>{{ when(doc.created_at) }}</td>
            <td>{{ doc.chunks_count || '—' }}</td>
            <td>
              <span class="status" :class="doc.status">{{ STATUS_LABELS[doc.status] || doc.status }}</span>
            </td>
            <td>{{ doc.courses_count ?? 0 }}</td>
          </tr>
        </tbody>
      </table>

      <div class="row end" style="margin-top: 1rem">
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
