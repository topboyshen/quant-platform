import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError } from '../../api/client'
import { setAuthed } from '../../router'
import { accountSummary } from './accountSummary'
import { readLedger, type Ledger } from './signalLedger'
import { readValuation, type Valuation } from './ledgerValuation'

// The read-only ledger decides when market data may be queried. Use its clock,
// not the browser's timezone or a weekday guess about the exchange calendar.
const base = '/research-library/ledger.json'
const live = '/market/portfolio'

export function useLedgerFeed() {
  const router = useRouter(), route = useRoute()
  const result = shallowRef<Ledger>(), valuation = shallowRef<Valuation>()
  const offline = location.protocol === 'file:' || !!document.getElementById('positions')
  const busy = ref(false), error = ref(''), warning = ref('')
  let active: AbortController | undefined
  let next: ReturnType<typeof setTimeout> | undefined
  let expiry: ReturnType<typeof setTimeout> | undefined

  function pause() {
    clearTimeout(next)
    clearTimeout(expiry)
    active?.abort()
    active = undefined
    valuation.value = undefined
    busy.value = false
  }

  function schedule(path: string, ms: number) {
    if (offline || document.hidden) return
    // A sleeping tab can miss the exchange close. Check the calendar again
    // instead of requesting quotes for a session that has already ended.
    const due = Date.now() + ms
    next = setTimeout(() => void read(Date.now() > due + 60_000 ? base : path), ms)
  }

  async function read(path: string, manual = false) {
    if ((!offline && document.hidden) || active) return
    clearTimeout(next)
    const request = new AbortController()
    active = request
    busy.value = true
    error.value = ''
    const start = performance.now()
    const timeout = setTimeout(() => request.abort(), 15_000)
    try {
      const response = await api<Ledger>(path, { signal: request.signal, cache: 'no-store', redirect: 'error' })
      if (active !== request) return
      if (request.signal.aborted) throw new Error('timed out')
      const ledger = readLedger(response)
      if (result.value && ledger.as_of < result.value.as_of) throw new Error('older snapshot')
      result.value = ledger
      clearTimeout(expiry)
      valuation.value = undefined
      warning.value = ''
      if (!ledger.valuation) {
        schedule(base, 60_000)
        return
      }
      try {
        valuation.value = readValuation(ledger)
      } catch {
        warning.value = '持仓估值未核平。账本仍可查，请稍后刷新。'
        schedule(base, 60_000)
        return
      }
      if (offline) return
      const { expires_at, refresh_at } = valuation.value
      const now = Date.parse(ledger.as_of) + (performance.now() - start)
      if (expires_at) {
        const expire = () => {
          valuation.value = undefined
          warning.value = '盘中报价已过期，待取得新报价后再显示估值。'
          if (!refresh_at) schedule(base, 60_000)
        }
        const wait = Date.parse(expires_at) - now
        if (wait <= 0) expire()
        else expiry = setTimeout(expire, wait)
      }
      if (refresh_at) {
        const delay = Math.max(path === live ? 10_000 : 0, Date.parse(refresh_at) - now)
        if (delay > 2_147_000_000) schedule(base, 2_147_000_000)
        else schedule(live, delay)
      }
    } catch (e) {
      if (active !== request) return
      clearTimeout(expiry)
      valuation.value = undefined
      if (e instanceof ApiError && (e.status === 401 || e.status === 403)) {
        result.value = undefined
        setAuthed(false)
        await router.replace({ name: 'login', query: { redirect: route.fullPath } })
      } else if (result.value && !manual) {
        warning.value = '行情更新失败，估值已失效。下方为上次核对的账本，请留意查询时间。'
        schedule(base, 60_000)
      } else {
        result.value = undefined
        error.value = '暂时无法读取或核对账本。请稍后刷新，仍可单独查看最新信号。'
        schedule(base, 60_000)
      }
    } finally {
      clearTimeout(timeout)
      if (active === request) {
        active = undefined
        busy.value = false
      }
    }
  }

  function visible() {
    if (document.hidden) pause()
    else {
      // A tab may return after the market closed. Forget any earlier live
      // status and ask the reader for a new schedule before requesting quotes.
      void read(base)
    }
  }
  onMounted(() => {
    if (!offline) document.addEventListener('visibilitychange', visible)
    void read(base)
  })
  onBeforeUnmount(() => {
    document.removeEventListener('visibilitychange', visible)
    pause()
  })

  const summary = computed(() => result.value && accountSummary(result.value, valuation.value, offline))
  return { result, summary, offline, busy, error, warning, load: () => read(base, true) }
}
