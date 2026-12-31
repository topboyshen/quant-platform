import { onMounted, ref, shallowRef } from 'vue'

export function useStudyFile<T>(
  props: { embedded?: File },
  open: (file: File) => Promise<T>,
  options: { message: string; beforeShow?: () => void; afterShow?: (report: T) => void },
) {
  const report = shallowRef<T>()
  const busy = ref(false), error = ref('')

  async function read(file?: File) {
    if (!file || busy.value) return
    busy.value = true
    report.value = undefined
    error.value = ''
    try {
      const next = await open(file)
      // Reset filters first. Trend and industry need the new computed rows to select a starting point.
      options.beforeShow?.()
      report.value = next
      options.afterShow?.(next)
    } catch {
      error.value = options.message
    } finally {
      busy.value = false
    }
  }

  function choose(event: Event) {
    const input = event.target as HTMLInputElement
    void read(input.files?.[0])
    input.value = ''
  }

  onMounted(() => { void read(props.embedded) })
  return { report, busy, error, choose }
}
