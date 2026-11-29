<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import UploadForm from './components/UploadForm.vue'
import DocumentList from './components/DocumentList.vue'
import DocumentDetails from './components/DocumentDetails.vue'
import CourseList from './components/CourseList.vue'
import CourseView from './components/CourseView.vue'
import { useDocumentsStore } from './stores/documents.js'
import { useUiStore } from './stores/ui.js'
import { refreshAll } from './stores/refreshAll.js'

const docs = useDocumentsStore()
const ui = useUiStore()

const view = ref('documents') // documents | courses | course
const courseId = ref(null)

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
  const match = /^#\/courses\/(\d+)$/.exec(location.hash)
  if (match) {
    courseId.value = Number(match[1])
    view.value = 'course'
  } else if (location.hash === '#/courses') {
    view.value = 'courses'
  } else {
    view.value = 'documents'
  }
}

function go(target) {
  location.hash = target === 'documents' ? '#/' : '#/courses'
}

async function onUploaded(uploaded) {
  docs.setNotice(
    uploaded.length === 1
      ? `Файл «${uploaded[0].file_name}» загружен. Нажмите «Обработать», чтобы извлечь текст и разбить его на фрагменты.`
      : `Загружено файлов: ${uploaded.length}. Нажмите «Обработать» у каждого или «Обработать все».`,
  )
  await refreshAll()
}
</script>

<template>
  <div class="page" :class="{ wide: view === 'course' }">
    <header class="top">
      <h1>Курс из документа</h1>
      <nav class="nav">
        <a href="#/" :class="{ active: view === 'documents' }" @click.prevent="go('documents')">Документы</a>
        <a href="#/courses" :class="{ active: view !== 'documents' }" @click.prevent="go('courses')">Курсы</a>
      </nav>
    </header>

    <div v-if="ui.loadError" class="alert error">{{ ui.loadError }}</div>

    <template v-if="view === 'documents'">
      <p class="subtitle">
        Загрузите документ и нажмите «Обработать»: система извлечёт текст, очистит его и разобьёт на фрагменты.
      </p>
      <UploadForm @uploaded="onUploaded" />
      <div v-if="docs.notice" class="alert ok">{{ docs.notice }}</div>
      <DocumentList />
      <DocumentDetails />
    </template>

    <CourseList v-else-if="view === 'courses'" />

    <CourseView v-else :course-id="courseId" @back="go('courses')" @changed="refreshAll" />
  </div>
</template>
