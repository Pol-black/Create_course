import { ref } from 'vue'
import { defineStore } from 'pinia'

export const useUiStore = defineStore('ui', () => {
  const loadError = ref('')

  function setLoadError(message) {
    loadError.value = message || ''
  }

  function clearLoadError() {
    loadError.value = ''
  }

  return { loadError, setLoadError, clearLoadError }
})
