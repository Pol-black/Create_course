<script setup>
import { ref } from 'vue'
import { deleteCourse } from '../../shared/api.js'
import { useCoursesStore } from '../../stores/courses.js'
import { refreshAll } from '../../stores/refreshAll.js'

const coursesStore = useCoursesStore()

const busy = ref(false)
const error = ref('')

function openCourse(id) {
  location.hash = `#/courses/${id}`
}

function openCreate() {
  location.hash = '#/create'
}

async function run(action) {
  busy.value = true
  error.value = ''
  try {
    return await action()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function remove(course) {
  if (!confirm(`Удалить курс «${course.title}» со всеми разделами и версиями?`)) return
  await run(() => deleteCourse(course.id))
  await refreshAll()
}

const when = (iso) => new Date(iso).toLocaleString('ru-RU')
</script>

<template>
  <div class="card">
    <div class="row">
      <h2>Курсы</h2>
      <button class="primary" type="button" @click="openCreate">Создать курс</button>
    </div>
    <p class="hint">
      «Создать курс» откроет вкладку Документы в режиме выбора. Один и тот же набор файлов может дать несколько курсов.
    </p>

    <div v-if="error" class="alert error">{{ error }}</div>
    <p v-if="!coursesStore.courses.length" class="hint">Курсов пока нет.</p>

    <table v-else>
      <thead>
        <tr><th>Курс</th><th>Документы</th><th>Разделов</th><th>Изменён</th><th></th></tr>
      </thead>
      <tbody>
        <tr v-for="c in coursesStore.courses" :key="c.id">
          <td>
            <a href="#" @click.prevent="openCourse(c.id)">{{ c.title }}</a>
            <span v-if="c.status === 'GENERATING'" class="status PROCESSING">создаётся…</span>
            <span v-else-if="c.status === 'FAILED'" class="status FAILED">ошибка</span>
          </td>
          <td class="fname">{{ c.document_names.join(', ') }}</td>
          <td>{{ c.sections_count }}</td>
          <td>{{ when(c.updated_at) }}</td>
          <td class="actions">
            <button class="primary" @click="openCourse(c.id)">Открыть</button>
            <button :disabled="busy" @click="remove(c)">Удалить</button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
