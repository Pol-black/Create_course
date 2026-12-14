<script setup>
/**
 * Два шага: тема (+ файлы курса) → найденные фрагменты с галочками → создать раздел.
 * Чанки не открываем на отдельной странице — только превью.
 */
import { computed, ref, watch } from 'vue'
import { generateSectionByTopic, searchSectionsByTopic } from '../../shared/api.js'

const props = defineProps({
  courseId: { type: Number, required: true },
  documents: { type: Array, default: () => [] },
  sections: { type: Array, default: () => [] },
  selectedSectionId: { type: Number, default: null },
})
const emit = defineEmits(['close', 'created'])

const step = ref(1)
const topic = ref('')
const allDocs = ref(true)
const docSelected = ref({})
const afterMode = ref('end') // end | after
const hits = ref([]) 
const selected = ref({})
const busy = ref(false)
const error = ref('')

const MAX_INPUT = 12000

watch(
  () => props.documents,
  (docs) => {
    const next = {}
    for (const d of docs) next[d.id] = true
    docSelected.value = next
  },
  { immediate: true },
)

const selectedDocIds = computed(() => {
  if (allDocs.value) return null
  return props.documents.filter((d) => docSelected.value[d.id]).map((d) => d.id)
})

const selectedChunkIds = computed(() =>
  hits.value.filter((h) => selected.value[h.chunk_id]).map((h) => h.chunk_id),
)

/** Сколько отмеченных фрагментов примерно влезут в LLM_MAX_INPUT_CHARS (оценка по excerpt). */
const fitCount = computed(() => {
  let used = 0
  let count = 0
  for (const h of hits.value) {
    if (!selected.value[h.chunk_id]) continue
    const size = Math.max(220, (h.excerpt?.length || 0) + 100)
    if (used + size > MAX_INPUT && count > 0) break
    used += size
    count += 1
  }
  return count
})

function scorePct(score) {
  return `${Math.round((Number(score) || 0) * 100)}%`
}

function pagesLabel(h) {
  if (!h.page_from) return ''
  if (h.page_to && h.page_to !== h.page_from) return `стр. ${h.page_from}–${h.page_to}`
  return `стр. ${h.page_from}`
}

async function findMaterial() {
  error.value = ''
  const t = topic.value.trim()
  if (!t) {
    error.value = 'Укажите тему раздела'
    return
  }
  if (!allDocs.value && !(selectedDocIds.value || []).length) {
    error.value = 'Выберите хотя бы один документ курса'
    return
  }
  busy.value = true
  try {
    const data = await searchSectionsByTopic(props.courseId, t, selectedDocIds.value)
    hits.value = data.hits || []
    const next = {}
    for (const h of hits.value) next[h.chunk_id] = !!h.preselected
    selected.value = next
    step.value = 2
    if (!hits.value.length) {
      error.value = 'В документах курса нет материала по теме. Уточните формулировку или отметьте все документы.'
    }
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function createSection() {
  error.value = ''
  const ids = selectedChunkIds.value
  if (!ids.length) {
    error.value = 'Отметьте хотя бы один фрагмент'
    return
  }
  busy.value = true
  try {
    const after =
      afterMode.value === 'after' && props.selectedSectionId
        ? props.selectedSectionId
        : null
    const section = await generateSectionByTopic(props.courseId, {
      topic: topic.value.trim(),
      chunkIds: ids,
      afterSectionId: after,
    })
    emit('created', section)
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="topic-overlay" @click.self="emit('close')">
    <div class="topic-dialog card" role="dialog" aria-modal="true">
      <div class="row">
        <h2>Раздел по теме</h2>
        <button type="button" :disabled="busy" @click="emit('close')">Закрыть</button>
      </div>

      <p v-if="error" class="alert error">{{ error }}</p>

      <template v-if="step === 1">
        <p class="hint">
          Найдём фрагменты материалов курса по смыслу темы. Раздел напишется только по выбранным источникам.
        </p>
        <label>Тема раздела
          <input
            v-model="topic"
            type="text"
            placeholder="Например: обработка исключений"
            :disabled="busy"
            @keydown.enter.prevent="findMaterial"
          />
        </label>

        <fieldset class="topic-docs">
          <legend>Где искать</legend>
          <label class="inline">
            <input v-model="allDocs" type="checkbox" :disabled="busy" />
            Все документы курса
          </label>
          <div v-if="!allDocs" class="topic-doc-list">
            <label v-for="d in documents" :key="d.id" class="inline">
              <input v-model="docSelected[d.id]" type="checkbox" :disabled="busy" />
              {{ d.file_name }}
            </label>
          </div>
        </fieldset>

        <div class="row end">
          <button class="primary" type="button" :disabled="busy" @click="findMaterial">
            {{ busy ? 'Ищем…' : 'Найти материал' }}
          </button>
        </div>
      </template>

      <template v-else>
        <p class="hint">Тема: <strong>{{ topic.trim() }}</strong></p>

        <div v-if="hits.length" class="topic-hits">
          <label v-for="h in hits" :key="h.chunk_id" class="topic-hit">
            <input v-model="selected[h.chunk_id]" type="checkbox" :disabled="busy" />
            <span class="topic-hit-body">
              <span class="topic-hit-meta">
                <strong>{{ h.file_name }}</strong>
                <template v-if="h.heading"> · {{ h.heading }}</template>
                <template v-if="pagesLabel(h)"> · {{ pagesLabel(h) }}</template>
                · схожесть {{ scorePct(h.score) }}
              </span>
              <span class="topic-hit-excerpt">{{ h.excerpt }}</span>
            </span>
          </label>
          <p class="hint">
            Выбрано {{ selectedChunkIds.length }}, в раздел примерно поместится {{ fitCount }}
            (лишнее обрежет лимит входа модели).
          </p>
        </div>
        <p v-else class="hint">Ничего не найдено — вернитесь и уточните тему.</p>

        <fieldset v-if="hits.length" class="topic-docs">
          <legend>Куда вставить</legend>
          <label class="inline">
            <input v-model="afterMode" type="radio" value="end" :disabled="busy" />
            В конец курса
          </label>
          <label class="inline">
            <input
              v-model="afterMode"
              type="radio"
              value="after"
              :disabled="busy || !selectedSectionId"
            />
            После выбранного раздела
            <template v-if="selectedSectionId">
              ({{ sections.find((s) => s.id === selectedSectionId)?.title || 'текущий' }})
            </template>
          </label>
        </fieldset>

        <div class="row end">
          <button type="button" :disabled="busy" @click="step = 1; error = ''">Назад</button>
          <button
            class="primary"
            type="button"
            :disabled="busy || !selectedChunkIds.length"
            @click="createSection"
          >
            {{ busy ? 'Создаём…' : 'Создать раздел' }}
          </button>
        </div>
      </template>
    </div>
  </div>
</template>
