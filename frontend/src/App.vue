<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import UploadForm from './features/documents/UploadForm.vue'
import DocumentList from './features/documents/DocumentList.vue'
import DocumentDetails from './features/documents/DocumentDetails.vue'
import ChunkEditor from './features/documents/ChunkEditor.vue'
import CourseList from './features/courses/CourseList.vue'
import MethodStep from './features/courses/MethodStep.vue'
import CreateChunksStep from './features/courses/CreateChunksStep.vue'
import CourseView from './features/courses/CourseView.vue'
import { MAX_DOCUMENTS_PER_COURSE } from './shared/constants.js'
import { useDocumentsStore } from './stores/documents.js'
import { useUiStore } from './stores/ui.js'
import { refreshAll } from './stores/refreshAll.js'

const docs = useDocumentsStore()
const ui = useUiStore()

const view = ref('documents') // documents | chunks | courses | course | createMethod | createChunks
const createMode = ref(false)
const currentHash = ref(location.hash)
const courseId = ref(null)
const chunkDocId = ref(null)

onMounted(() => {
  readHash()
  window.addEventListener('hashchange', readHash)
  refreshAll()
  docs.startPolling(refreshAll)
})
onBeforeUnmount(() => {
  docs.stopPolling()
  window.removeEventListener('hashchange', readHash)
})

function readHash() {
  currentHash.value = location.hash
  const courseMatch = /^#\/courses\/(\d+)$/.exec(location.hash)
  const chunksMatch = /^#\/documents\/(\d+)\/chunks$/.exec(location.hash)
  if (location.hash.startsWith('#/create/method')) {
    view.value = 'createMethod'
    createMode.value = false
    courseId.value = null
    chunkDocId.value = null
  } else if (location.hash.startsWith('#/create/chunks/')) {
    view.value = 'createChunks'
    createMode.value = false
    courseId.value = null
    chunkDocId.value = null
  } else if (chunksMatch) {
    chunkDocId.value = Number(chunksMatch[1])
    view.value = 'chunks'
    createMode.value = false
  } else if (location.hash === '#/courses/new' || location.hash === '#/create') {
    if (location.hash === '#/courses/new') {
      history.replaceState(null, '', `${location.pathname}${location.search}#/create`)
    }
    courseId.value = null
    chunkDocId.value = null
    view.value = 'documents'
    createMode.value = true
  } else if (courseMatch) {
    courseId.value = Number(courseMatch[1])
    view.value = 'course'
    createMode.value = false
  } else if (location.hash === '#/courses') {
    view.value = 'courses'
    createMode.value = false
  } else {
    view.value = 'documents'
    chunkDocId.value = null
    createMode.value = false
  }
}

function go(target) {
  location.hash = target === 'documents' ? '#/' : '#/courses'
}

async function onUploaded(uploaded) {
  docs.setNotice(
    uploaded.length === 1
      ? `Файл «${uploaded[0].file_name}» загружен. Нажмите «Обработать», чтобы извлечь и очистить текст.`
      : `Загружено файлов: ${uploaded.length}. Нажмите «Обработать» у каждого или «Обработать все».`,
  )
  await refreshAll()
}
</script>

<template>
  <div class="page" :class="{ wide: view === 'course' || view === 'chunks' || view === 'createChunks' }">
    <header class="top">
      <h1>Прототип курса</h1>
      <nav class="nav">
        <a
          href="#/"
          :class="{ active: view === 'documents' || view === 'chunks' || view === 'createMethod' || view === 'createChunks' }"
          @click.prevent="go('documents')"
        >Документы</a>
        <a
          href="#/courses"
          :class="{ active: view === 'courses' || view === 'course' }"
          @click.prevent="go('courses')"
        >Курсы</a>
      </nav>
    </header>

    <div v-if="ui.loadError" class="alert error">{{ ui.loadError }}</div>

    <ChunkEditor
      v-if="view === 'chunks'"
      :doc-id="chunkDocId"
      @back="go('documents')"
    />

    <template v-else-if="view === 'documents'">
      <p v-if="createMode" class="subtitle">
        Отметьте обработанные документы (не больше {{ MAX_DOCUMENTS_PER_COURSE }}) и нажмите «Создать курс».
      </p>
      <p v-else class="subtitle">
        Загрузите документ и нажмите «Обработать»: система извлечёт и очистит текст. Фрагменты создаются при создании курса, после выбора метода.
        Курс создаётся на странице «Курсы».
      </p>
      <UploadForm @uploaded="onUploaded" />
      <div v-if="docs.notice" class="alert ok">{{ docs.notice }}</div>
      <DocumentList :create-mode="createMode" />
      <DocumentDetails v-if="!createMode" />
    </template>

    <MethodStep v-else-if="view === 'createMethod'" :hash="currentHash" />

    <CreateChunksStep v-else-if="view === 'createChunks'" :hash="currentHash" />

    <CourseList v-else-if="view === 'courses'" />

    <CourseView v-else :course-id="courseId" @back="go('courses')" @changed="refreshAll" />
  </div>
</template>
