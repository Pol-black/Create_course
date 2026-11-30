import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { listDocuments } from '../shared/api.js'

export const useDocumentsStore = defineStore('documents', () => {
  const documents = ref([])
  const selected = ref({ id: null, tab: 'text' })
  const notice = ref('')
  const version = ref(0)

  const selectedDoc = computed(
    () => documents.value.find((d) => d.id === selected.value.id) || null,
  )
  const hasProcessing = computed(() =>
    documents.value.some((d) => d.status === 'PROCESSING'),
  )

  async function refresh() {
    documents.value = await listDocuments()
    version.value++
  }

  function select(doc, tab) {
    selected.value = { id: doc.id, tab }
  }

  function setNotice(text) {
    notice.value = text
  }

  let timer = null

  function startPolling(onTick) {
    stopPolling()
    timer = setInterval(() => {
      if (hasProcessing.value) onTick()
    }, 2000)
  }

  function stopPolling() {
    if (timer) {
      clearInterval(timer)
      timer = null
    }
  }

  return {
    documents,
    selected,
    notice,
    version,
    selectedDoc,
    hasProcessing,
    refresh,
    select,
    setNotice,
    startPolling,
    stopPolling,
  }
})
