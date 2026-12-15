import type { SpecTask } from '../types/specs'

export interface TaskGroup {
  title: string
  tasks: SpecTask[]
}

/**
 * Tasks grouped by the numbered section they belong to. Sections come from the headings of
 * tasks.md ("## 1. Helper y prueba"); a task joins the section whose number is the first
 * segment of its id ("1.2" → 1). Tasks without a matching section go to a trailing group.
 */
export function groupTasks(tasks: SpecTask[], text: string): TaskGroup[] {
  const titles = new Map<string, string>()
  for (const m of text.matchAll(/^#{2,3}\s+(\d+)[.)]?\s*(.*)$/gm)) titles.set(m[1], m[2].trim() || m[1])
  const groups = new Map<string, TaskGroup>()
  for (const task of tasks) {
    const key = task.id?.split('.')[0] ?? ''
    const title = titles.get(key) ?? (key ? `Sección ${key}` : 'Otras')
    const group = groups.get(title) ?? { title, tasks: [] }
    group.tasks.push(task)
    groups.set(title, group)
  }
  return [...groups.values()]
}
