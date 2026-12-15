import { computed } from 'vue'
import { useDashboard } from './dashboard'

export function playbackPosition(
  position: number,
  duration: number | null,
  running: boolean,
  elapsed: number,
) {
  const advanced = Math.max(0, position + (running ? Math.max(0, elapsed) : 0))
  return duration === null ? advanced : Math.min(duration, advanced)
}

export function formatTime(milliseconds: number | null) {
  if (milliseconds === null) return '—'
  const seconds = Math.max(0, Math.floor(milliseconds / 1000))
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

export function usePlayback() {
  const { state, clock, receivedAt, connected, selectedSource } = useDashboard()
  const source = computed(() => {
    const snapshot = state.value
    if (!snapshot) return null
    return snapshot.sources.find(item => item.id === (selectedSource.value ?? snapshot.active_source)) ?? null
  })

  const position = computed(() => {
    const sourceState = source.value
    if (!sourceState || sourceState.position_ms === null) return null
    return playbackPosition(
      sourceState.position_ms, sourceState.track?.duration_ms ?? null,
      connected.value && sourceState.status === 'playing' && sourceState.active,
      clock.value - receivedAt.value,
    )
  })
  return { source, position }
}
