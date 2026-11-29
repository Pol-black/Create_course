import { useCoursesStore } from './courses.js'
import { useDocumentsStore } from './documents.js'
import { useUiStore } from './ui.js'

export async function refreshAll() {
  const docs = useDocumentsStore()
  const courses = useCoursesStore()
  const ui = useUiStore()

  try {
    await Promise.all([docs.refresh(), courses.refresh()])
    ui.clearLoadError()
  } catch (e) {
    ui.setLoadError(`Не удалось получить данные: ${e.message}`)
  }
}
