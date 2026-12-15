import { computed, inject, onMounted, onUnmounted, ref, shallowRef, type InjectionKey } from 'vue'
import { labels } from './strings'
import type { DeviceAction, PairingAction, PlaybackPolicy, PlayerAction, RepeatMode, Snapshot, SourceId } from './types'

const api = '/api/v1'

export function createDashboard() {
  const state = shallowRef<Snapshot | null>(null)
  const pending = ref(false)
  const connected = ref(false)
  const loading = ref(true)
  const error = ref('')
  const clock = ref(Date.now())
  const receivedAt = ref(clock.value)
  const operator = ref(false)
  const localSource = ref<SourceId | null>(null)
  const canControl = computed(() => state.value?.mode === 'demo' || operator.value)
  const selectedSource = computed(() => localSource.value ?? state.value?.selected_source ?? null)
  let stream: EventSource | undefined
  let clockTimer: number | undefined
  let retryTimer: number | undefined
  let refreshing = false
  let streamOnline = false
  let disposed = false

  async function checkSession() {
    try {
      const response = await fetch(`${api}/session`, { cache: 'no-store', signal: AbortSignal.timeout(6000) })
      operator.value = response.ok && (await response.json()).can_control === true
    } catch {
      operator.value = false
    }
  }

  function accept(snapshot: Snapshot) {
    if (disposed || (state.value && snapshot.observed_at < state.value.observed_at)) return
    state.value = snapshot
    receivedAt.value = Date.now()
    clock.value = receivedAt.value
  }

  async function refresh() {
    if (refreshing) return
    refreshing = true
    try {
      const response = await fetch(`${api}/state`, {
        headers: { Accept: 'application/json' },
        cache: 'no-store',
        signal: AbortSignal.timeout(6000),
      })
      if (!response.ok) throw new Error('State request failed')
      accept(await response.json() as Snapshot)
      connected.value = true
      if (state.value?.mode === 'live') void checkSession()
    } catch {
      if (!streamOnline) connected.value = false
    } finally {
      loading.value = false
      refreshing = false
    }
  }

  async function post(path: string, body: object) {
    if (pending.value || !connected.value || !canControl.value) return false
    pending.value = true
    error.value = ''
    try {
      const response = await fetch(api + path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-HiFi-Action': '1' },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(9000),
      })
      if (!response.ok) {
        if (response.status === 403 && state.value?.mode === 'live') void checkSession()
        throw new Error('Command rejected')
      }
      accept(await response.json() as Snapshot)
      return true
    } catch {
      error.value = labels.requestError
      return false
    } finally {
      pending.value = false
    }
  }

  onMounted(() => {
    void refresh()
    clockTimer = window.setInterval(() => { clock.value = Date.now() }, 250)
    retryTimer = window.setInterval(() => {
      if (!streamOnline) void refresh()
    }, 5000)

    if (!window.EventSource) return
    stream = new EventSource(`${api}/events`)
    stream.onmessage = event => {
      try {
        accept(JSON.parse(event.data) as Snapshot)
        connected.value = true
        if (!streamOnline && state.value?.mode === 'live') void checkSession()
        streamOnline = true
        loading.value = false
      } catch {
        streamOnline = false
      }
    }
    stream.onerror = () => {
      streamOnline = false
      connected.value = false
    }
  })
  onUnmounted(() => {
    disposed = true
    stream?.close()
    window.clearInterval(clockTimer)
    window.clearInterval(retryTimer)
  })

  return {
    state, pending, connected, loading, error, clock, receivedAt, refresh, canControl, selectedSource,
    selectSource: (source: SourceId) => {
      if (state.value?.mode === 'live') localSource.value = source
      else void post(`/player/${source}/action`, { action: 'select' })
    },
    player: (source: SourceId, action: PlayerAction, value?: number | boolean | RepeatMode) =>
      post(`/player/${source}/action`, { action, value }),
    master: (body: { level?: number; muted?: boolean }) => post('/audio/volume', body),
    pair: (action: PairingAction, confirmation?: { confirmation_id: string; accept: boolean }) =>
      post('/bluetooth/pairing', { action, ...confirmation }),
    device: (id: string, action: DeviceAction, volume?: { level?: number; muted?: boolean }) =>
      post(`/bluetooth/devices/${encodeURIComponent(id)}`, { action, ...volume }),
    setPolicy: (policy: PlaybackPolicy) => post('/playback/policy', { policy }),
  }
}

export type Dashboard = ReturnType<typeof createDashboard>
export const dashboardKey: InjectionKey<Dashboard> = Symbol('dashboard')

export function useDashboard() {
  const dashboard = inject(dashboardKey)
  if (!dashboard) throw new Error('Dashboard is not provided')
  return dashboard
}
