<script setup>
import { computed, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import ChunkEditor from '../documents/ChunkEditor.vue'
import { generateCourseFrom, request } from '../../shared/api.js'
import { MAX_DOCUMENTS_PER_COURSE } from '../../shared/constants.js'
import { useDocumentsStore } from '../../stores/documents.js'
import { refreshAll } from '../../stores/refreshAll.js'

const props = defineProps({
  hash: { type: String, required: true },
})

const docsStore = useDocumentsStore()
const { documents } = storeToRefs(docsStore)

const busy = ref(false)
const error = ref('')
const conflictOpen = ref(false)

const query = computed(() => new URLSearchParams(props.hash.split('?')[1] || ''))

const docIds = computed(() =>
  (query.value.get('docs') || '')
    .split(',')
    .map((id) => Number(id))
    .filter((id) => Number.isInteger(id) && id > 0),
)

const method = computed(() => query.value.get('method') || 'baseline')

const setIds = computed(() =>
  (query.value.get('sets') || '')
    .split(',')
    .map((id) => Number(id))
    .filter((id) => Number.isInteger(id) && id > 0),
)

const setsByDoc = ref(new Map())
const setsError = ref('')

async function loadSetOwners() {
  setsError.value = ''
  const owners = new Map()
  if (!setIds.value.length || setIds.value.length !== docIds.value.length) {
    setsByDoc.value = owners
    return
  }
  try {
    const infos = await Promise.all(
      setIds.value.map((id) => request(`/documents/chunk-sets/${id}`)),
    )
    for (const info of infos) {
      if (!docIds.value.includes(info.document_id) || owners.has(info.document_id)) {
        setsError.value = 'Наборы фрагментов не соответствуют выбранным документам. Вернитесь к выбору метода.'
        setsByDoc.value = new Map()
        return
      }
      if (info.method !== method.value) {
        setsError.value = 'Наборы фрагментов созданы другим методом. Вернитесь к выбору метода.'
        setsByDoc.value = new Map()
        return
      }
      owners.set(info.document_id, info.id)
    }
    setsByDoc.value = owners
  } catch (e) {
    setsError.value = e.message
    setsByDoc.value = new Map()
  }
}

watch([setIds, docIds, method], loadSetOwners, { immediate: true })

const currentSetId = computed(() => setsByDoc.value.get(currentDocId.value) || null)

const stateQuery = computed(
  () => `docs=${docIds.value.join(',')}&method=${method.value}&sets=${setIds.value.join(',')}`,
)

const currentDocId = computed(() => {
  const match = /^#\/create\/chunks\/(\d+)/.exec(props.hash)
  return match ? Number(match[1]) : null
})

const selectedDocs = computed(() =>
  docIds.value
    .map((id) => documents.value.find((d) => d.id === id))
    .filter(Boolean),
)

watch(
  [docIds, setIds],
  ([ids, sets]) => {
    if (!ids.length) location.hash = '#/create'
    else if (sets.length !== ids.length) {
      location.hash = `#/create/method?docs=${ids.join(',')}&method=${method.value}`
    }
  },
  { immediate: true },
)

function openDoc(id) {
  location.hash = `#/create/chunks/${id}?${stateQuery.value}`
}

function backToMethod() {
  location.hash = `#/create/method?${stateQuery.value}`
}

function cancel() {
  location.hash = '#/courses'
}

async function submit(flags = {}) {
  error.value = ''
  conflictOpen.value = false
  busy.value = true
  try {
    await docsStore.refresh()
    const alive = new Set(documents.value.map((d) => d.id))
    const ids = docIds.value.filter((id) => alive.has(id))
    if (!ids.length) {
      error.value = 'Выбранные документы больше недоступны. Обновите выбор.'
      return
    }
    if (ids.length > MAX_DOCUMENTS_PER_COURSE) {
      error.value = `В один курс можно взять не больше ${MAX_DOCUMENTS_PER_COURSE} документов.`
      return
    }
    if (ids.length !== docIds.value.length) {
      error.value = 'Часть выбранных документов больше недоступна. Вернитесь к выбору документов.'
      return
    }
    const course = await generateCourseFrom(ids, { ...flags, chunkSetIds: setIds.value })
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
</script>

<template>
  <div>
    <div v-if="error" class="alert error">{{ error }}</div>
    <div v-if="setsError" class="alert error">{{ setsError }}</div>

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

    <div class="create-chunks">
      <aside class="card create-chunks-side">
        <h3>Документы курса</h3>
        <button
          v-for="doc in selectedDocs"
          :key="doc.id"
          type="button"
          class="create-chunks-doc"
          :class="{ active: doc.id === currentDocId }"
          @click="openDoc(doc.id)"
        >{{ doc.file_name }}</button>
      </aside>

      <ChunkEditor
        v-if="currentDocId && currentSetId"
        :doc-id="currentDocId"
        :chunk-set-id="currentSetId"
        @back="backToMethod"
      />
    </div>

    <div class="row end" style="margin-top: 1rem">
      <button type="button" :disabled="busy" @click="backToMethod">Назад к методу</button>
      <button type="button" :disabled="busy" @click="cancel">Отмена</button>
      <button class="primary" type="button" :disabled="busy || !docIds.length || !!setsError || setsByDoc.size !== docIds.length" @click="submit()">
        {{ busy ? 'Создаём…' : 'Создать курс' }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.create-chunks {
  display: grid;
  grid-template-columns: 240px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}
.create-chunks-side {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.create-chunks-doc {
  text-align: left;
  overflow-wrap: anywhere;
}
.create-chunks-doc.active {
  border-color: var(--accent);
  color: var(--accent);
}
</style>
