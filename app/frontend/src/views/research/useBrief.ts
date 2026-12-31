import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError } from '../../api/client'
import { setAuthed } from '../../router'
import { briefCounts, verifyBrief, type Brief } from './nextSession'

export const qualityLabels = {
  pending: '收盘信号已生成。17:50 单独检查数据质量。',
  ok: '收盘数据检查正常。',
  warning: '数据检查有异常。请查看本次运行记录，核对异常项。',
}

export function useBrief(center = false) {
  const route = useRoute(), router = useRouter()
  const result = shallowRef<Brief>()
  const ready = computed(() => result.value?.state === 'ready' ? result.value : undefined)
  const counts = computed(() => ready.value && briefCounts(ready.value))
  const signals = computed(() => {
    if (!ready.value) return []
    const { close_day, watch } = ready.value
    return [...watch].sort((a, b) => Number(b.first === close_day) - Number(a.first === close_day))
  })
  const busy = ref(false), error = ref('')
  let signal: AbortController | undefined
  let timeout: ReturnType<typeof setTimeout> | undefined
  function reset() {
    signal?.abort()
    clearTimeout(timeout)
    result.value = undefined
  }
  function schedule(value: Brief, elapsed: number) {
    const wait = value.state === 'waiting' || value.state === 'unverified'
    const untilClose = value.state !== 'calendar' && value.for_day ? Date.parse(value.for_day + 'T15:00:00+08:00') - Date.parse(value.as_of) - elapsed : Infinity
    if (untilClose <= 0) throw new Error('收盘信号已过期')
    const lifetime = wait ? 60_000 : 300_000
    timeout = setTimeout(() => {
      result.value = undefined
      if (document.hidden) return
      void load()
    }, Math.max(0, Math.min(lifetime, untilClose)))
  }
  async function load() {
    reset()
    const request = new AbortController()
    signal = request
    busy.value = true
    error.value = ''
    const started = performance.now()
    try {
      const value = verifyBrief(await api<Brief>('/research-library/session.json' + (center ? '?center=1' : ''), {
        cache: 'no-store', redirect: 'error', signal: request.signal,
      }))
      if (request.signal.aborted) return
      schedule(value, performance.now() - started)
      result.value = value
    } catch (e) {
      if (request.signal.aborted) return
      if (e instanceof ApiError && (e.status === 401 || e.status === 403)) {
        setAuthed(false)
        await router.replace({ name: 'login', query: { redirect: route.fullPath } })
      } else {
        error.value = '暂时无法读取最新收盘记录，请稍后刷新。'
        timeout = setTimeout(visible, 60_000)
      }
    } finally {
      if (!request.signal.aborted) busy.value = false
    }
  }
  function visible() {
    if (!document.hidden) void load()
    else reset()
  }
  onMounted(() => {
    visible()
    document.addEventListener('visibilitychange', visible)
  })
  onBeforeUnmount(() => {
    reset()
    document.removeEventListener('visibilitychange', visible)
  })
  return { result, ready, signals, counts, busy, error, load }
}
