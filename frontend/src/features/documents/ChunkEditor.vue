<script setup>
import { computed, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useChunksStore } from '../../stores/chunks.js'
import { useDocumentsStore } from '../../stores/documents.js'

const props = defineProps({
  docId: { type: Number, required: true },
  chunkSetId: { type: Number, default: null },
})
const emit = defineEmits(['back'])

const docs = useDocumentsStore()
const store = useChunksStore()
const { chunks, busy, error, notice } = storeToRefs(store)

const fileName = computed(
  () => docs.documents.find((d) => d.id === props.docId)?.file_name || `Документ #${props.docId}`,
)

const selected = ref(new Set())
const editingId = ref(null)
const editHeading = ref('')
const editText = ref('')
const splitHeading = ref('')
const editTextarea = ref(null)
const showAdd = ref(false)
const newHeading = ref('')
const newText = ref('')

const selectedCount = computed(() => selected.value.size)
const canMerge = computed(() => selectedCount.value >= 2 && !busy.value)

watch(
  () => [props.docId, props.chunkSetId],
  async ([id, setId]) => {
    selected.value = new Set()
    editingId.value = null
    showAdd.value = false
    await store.load(id, setId)
  },
  { immediate: true },
)

function pages(c) {
  if (!c.page_from) return ''
  return c.page_from === c.page_to ? `стр. ${c.page_from}` : `стр. ${c.page_from}–${c.page_to}`
}

function toggle(id) {
  const next = new Set(selected.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  selected.value = next
}

function startEdit(c) {
  editingId.value = c.id
  editHeading.value = c.heading || ''
  editText.value = c.text
  splitHeading.value = ''
  showAdd.value = false
}

function cancelEdit() {
  editingId.value = null
  splitHeading.value = ''
  editTextarea.value = null
}

function setEditTextarea(el) {
  editTextarea.value = el
}

async function saveEdit() {
  const id = editingId.value
  if (!id) return
  const ok = await store.update(id, {
    text: editText.value,
    heading: editHeading.value.trim() ? editHeading.value.trim() : null,
  })
  if (!ok) return
  editingId.value = null
  selected.value = new Set()
}

async function splitHere() {
  const id = editingId.value
  if (!id) return
  const el = editTextarea.value
  const pos = el ? el.selectionStart : -1
  if (pos == null || pos <= 0 || pos >= editText.value.length) {
    store.setError('Поставьте курсор внутри текста (не в начале и не в конце) и нажмите «Разделить здесь»')
    return
  }
  const left = editText.value.slice(0, pos).trim()
  const right = editText.value.slice(pos).trim()
  if (!left || !right) {
    store.setError('После разделения обе части должны содержать текст')
    return
  }
  if (!confirm('Разделить фрагмент в позиции курсора на два?')) return
  const ok = await store.split(id, [
    { text: left, heading: editHeading.value.trim() || null },
    { text: right, heading: splitHeading.value.trim() || null },
  ])
  if (!ok) return
  editingId.value = null
  splitHeading.value = ''
  selected.value = new Set()
}

async function remove(c) {
  if (!confirm(`Удалить фрагмент #${c.position + 1}?`)) return
  const ok = await store.remove(c.id)
  if (!ok) return
  selected.value = new Set()
}

async function mergeSelected() {
  const ids = chunks.value.filter((c) => selected.value.has(c.id)).map((c) => c.id)
  if (ids.length < 2) return
  if (!confirm(`Объединить выбранные фрагменты (${ids.length})?`)) return
  const ok = await store.merge(ids)
  if (!ok) return
  selected.value = new Set()
}

async function addChunk() {
  if (!newText.value.trim()) {
    store.setError('Введите текст фрагмента')
    return
  }
  const ok = await store.create({
    text: newText.value,
    heading: newHeading.value.trim() || null,
  })
  if (!ok) return
  newHeading.value = ''
  newText.value = ''
  showAdd.value = false
  selected.value = new Set()
}
</script>

<template>
  <div class="card">
    <div class="row">
      <div>
        <button type="button" class="button-link" @click="emit('back')">← Назад</button>
        <h2 class="chunk-editor-title">Фрагменты: {{ fileName }}</h2>
      </div>
      <div class="toolbar">
        <button type="button" :disabled="busy" @click="showAdd = !showAdd; editingId = null">
          {{ showAdd ? 'Скрыть форму' : 'Добавить фрагмент' }}
        </button>
        <button type="button" :disabled="!canMerge" @click="mergeSelected">
          Объединить ({{ selectedCount }})
        </button>
      </div>
    </div>

    <div v-if="error" class="alert error">{{ error }}</div>
    <div v-if="notice" class="alert ok">{{ notice }}</div>

    <form v-if="showAdd" class="editor chunk-add-form" @submit.prevent="addChunk">
      <label>Заголовок (необязательно)
        <input v-model="newHeading" type="text" :disabled="busy" />
      </label>
      <label>Текст
        <textarea v-model="newText" class="mono" rows="5" :disabled="busy" required />
      </label>
      <div class="row end">
        <button type="submit" :disabled="busy">Создать</button>
      </div>
    </form>

    <p v-if="!chunks.length && !busy" class="hint">Фрагментов нет. Добавьте вручную или обработайте документ заново.</p>

    <div v-for="c in chunks" :key="c.id" class="chunk">
      <div class="chunk-head">
        <label class="chunk-meta">
          <input
            type="checkbox"
            :checked="selected.has(c.id)"
            :disabled="busy || editingId === c.id"
            @change="toggle(c.id)"
          />
          #{{ c.position + 1 }}
          <span v-if="c.heading && editingId !== c.id"> — {{ c.heading }}</span>
          <span v-if="pages(c)" class="hint"> {{ pages(c) }}</span>
          <span class="hint"> ({{ c.words }} слов)</span>
        </label>
        <div v-if="editingId !== c.id" class="toolbar">
          <button type="button" :disabled="busy" @click="startEdit(c)">Изменить</button>
          <button type="button" class="danger" :disabled="busy" @click="remove(c)">Удалить</button>
        </div>
      </div>

      <form v-if="editingId === c.id" class="editor" @submit.prevent="saveEdit">
        <label>Заголовок
          <input v-model="editHeading" type="text" :disabled="busy" />
        </label>
        <label>Текст
          <textarea
            :ref="setEditTextarea"
            v-model="editText"
            class="mono"
            rows="6"
            :disabled="busy"
            required
          />
        </label>
        <label>Заголовок новой части (необязательно)
          <input v-model="splitHeading" type="text" :disabled="busy" />
        </label>
        <p class="hint">Чтобы разделить: поставьте курсор в нужное место текста и нажмите «Разделить здесь». Поле выше — заголовок правой части.</p>
        <div class="row end">
          <button type="button" :disabled="busy" @click="cancelEdit">Отмена</button>
          <button type="button" :disabled="busy" @click="splitHere">Разделить здесь</button>
          <button type="submit" :disabled="busy">Сохранить</button>
        </div>
      </form>
      <pre v-else class="text-preview">{{ c.text }}</pre>
    </div>
  </div>
</template>
