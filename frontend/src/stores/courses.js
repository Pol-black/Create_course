import { ref } from 'vue'
import { defineStore } from 'pinia'
import { listCourses } from '../shared/api.js'

export const useCoursesStore = defineStore('courses', () => {
  const courses = ref([])

  async function refresh() {
    courses.value = await listCourses()
  }

  return { courses, refresh }
})
