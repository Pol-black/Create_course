<script setup>

import { ref } from 'vue'
import { uploadDocument } from '../../shared/api.js'


const emit = defineEmits(['uploaded'])

const busy = ref(false)        
const error = ref('')          
const dragOver = ref(false)    
const fileInput = ref(null)
const progress = ref('')

const ALLOWED = ['.pdf', '.docx', '.txt']
const MAX_MB = 5

function pickFile() {
  fileInput.value.click()
}

function extensionOf(file) {
  const dot = file.name.lastIndexOf('.')
  return dot === -1 ? '' : file.name.slice(dot).toLowerCase()
}

// Можно выбрать сразу несколько файлов: они загружаются по одному, ошибка одного не останавливает остальные
async function send(fileList) {
  const files = Array.from(fileList || [])
  if (!files.length) return

  busy.value = true
  error.value = ''
  progress.value = ''
  const uploaded = []
  const problems = []
  for (const [i, file] of files.entries()) {
    if (!ALLOWED.includes(extensionOf(file))) {
      problems.push(`«${file.name}»: можно загрузить только ${ALLOWED.join(', ')}`)
      continue
    }
    if (file.size > MAX_MB * 1024 * 1024) {
      problems.push(`«${file.name}»: файл больше ${MAX_MB} МБ`)
      continue
    }
    progress.value = `Загружаем ${i + 1} из ${files.length}: ${file.name}`
    try {
      uploaded.push(await uploadDocument(file))
    } catch (e) {
      problems.push(`«${file.name}»: ${e.message}`)
    }
  }
  busy.value = false
  progress.value = ''
  if (fileInput.value) fileInput.value.value = ''
  error.value = problems.join('\n')
  if (uploaded.length) emit('uploaded', uploaded)
}

function onDrop(event) {
  dragOver.value = false
  if (busy.value) return
  send(event.dataTransfer.files)
}
</script>

<template>
  <div class="card">
    <h2>Загрузить документ</h2>

    <div
      class="dropzone"
      :class="{ over: dragOver, busy }"
      @click="pickFile"
      @dragover.prevent="dragOver = true"
      @dragleave.prevent="dragOver = false"
      @drop.prevent="onDrop"
    >
      <template v-if="busy">
        <strong>{{ progress || 'Загружаем файлы…' }}</strong>
        <p class="hint">Файл только сохраняется, обработка начнётся по кнопке</p>
      </template>
      <template v-else>
        <strong>Перетащите файлы сюда или нажмите, чтобы выбрать (можно несколько)</strong>
        <p class="hint">PDF, DOCX или TXT, до 5 МБ каждый, до 10 файлов в одном курсе. Нужен текстовый документ, не скан.</p>
      </template>
    </div>

    <input
      ref="fileInput"
      type="file"
      accept=".pdf,.docx,.txt"
      multiple
      hidden
      @change="send($event.target.files)"
    />

    <div v-if="error" class="alert error" style="white-space: pre-line">{{ error }}</div>
  </div>
</template>