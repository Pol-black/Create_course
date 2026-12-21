import { ref } from 'vue'
import { defineStore } from 'pinia'
import {
  createChunk,
  deleteChunk,
  getChunks,
  mergeChunks,
  splitChunk,
  updateChunk,
} from '../features/documents/chunksApi.js'
import { refreshAll } from './refreshAll.js'

export const useChunksStore = defineStore('chunks', () => {
  const docId = ref(null)
  const chunkSetId = ref(null)
  const chunks = ref([])
  const busy = ref(false)
  const error = ref('')
  const notice = ref('')

  async function run(action, { keepNotice = false } = {}) {
    busy.value = true
    error.value = ''
    if (!keepNotice) notice.value = ''
    try {
      return await action()
    } catch (e) {
      error.value = e.message
      return undefined
    } finally {
      busy.value = false
    }
  }

  async function load(id, setId = null) {
    docId.value = id
    chunkSetId.value = setId || null
    const list = await run(() => getChunks(id, chunkSetId.value), { keepNotice: true })
    if (list === undefined) return false
    chunks.value = list
    return true
  }

  async function create(payload) {
    if (docId.value == null) return false
    const created = await run(() => createChunk(docId.value, payload, chunkSetId.value))
    if (created === undefined) return false
    notice.value = 'Фрагмент добавлен'
    await load(docId.value, chunkSetId.value)
    await refreshAll()
    return true
  }

  async function update(chunkId, data) {
    if (docId.value == null) return false
    const updated = await run(() => updateChunk(docId.value, chunkId, data, chunkSetId.value))
    if (updated === undefined) return false
    notice.value = 'Фрагмент сохранён'
    await load(docId.value, chunkSetId.value)
    await refreshAll()
    return true
  }

  async function remove(chunkId) {
    if (docId.value == null) return false
    const result = await run(() => deleteChunk(docId.value, chunkId, chunkSetId.value))
    if (result === undefined && error.value) return false
    notice.value = 'Фрагмент удалён'
    await load(docId.value, chunkSetId.value)
    await refreshAll()
    return true
  }

  async function merge(chunkIds) {
    if (docId.value == null) return false
    const merged = await run(() => mergeChunks(docId.value, chunkIds, chunkSetId.value))
    if (merged === undefined) return false
    notice.value = 'Фрагменты объединены'
    await load(docId.value, chunkSetId.value)
    await refreshAll()
    return true
  }

  async function split(chunkId, parts) {
    if (docId.value == null) return false
    const result = await run(() => splitChunk(docId.value, chunkId, parts, chunkSetId.value))
    if (result === undefined) return false
    notice.value = 'Фрагмент разделён'
    await load(docId.value, chunkSetId.value)
    await refreshAll()
    return true
  }

  function setError(message) {
    error.value = message
  }

  return {
    docId,
    chunks,
    busy,
    error,
    notice,
    load,
    create,
    update,
    remove,
    merge,
    split,
    setError,
  }
})
