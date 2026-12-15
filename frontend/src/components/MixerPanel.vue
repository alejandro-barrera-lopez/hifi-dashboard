<script setup lang="ts">
import { Bluetooth, ChevronDown, SlidersHorizontal, Usb, Volume2, VolumeX } from '@lucide/vue'
import { computed } from 'vue'
import { useDashboard } from '../dashboard'
import { labels as t, policyLabels, sourceLabels, sourceStatusLabels } from '../strings'
import type { BluetoothStream } from '../types'
import RangeSlider from './RangeSlider.vue'
import { sourceIcons } from './sourceIcons'

type Target = { kind: 'source'; id: 'spotify' | 'navidrome' }
  | { kind: 'device'; id: string }
  | { kind: 'master'; id: 'master' }

interface MixerRow {
  target: Target
  name: string
  icon: typeof Usb
  activity: string
  format: string
  level: number | null
  muted: boolean | null
  canSetLevel: boolean
  canMute: boolean
  suppressed?: boolean
}

const { state, canControl, connected, pending, player, device, master } = useDashboard()
const controlsAvailable = computed(() => canControl.value && connected.value && !pending.value)
const arbitration = computed(() => state.value?.arbitration)
const policyName = computed(() => {
  if (!arbitration.value) return null
  const { policy, status } = arbitration.value
  const title = policyLabels[policy].title
  const suffix = { active: '', standby: t.policyStandby, disabled: t.policyUnmanaged, degraded: t.policyDegraded }[status]
  return suffix ? `${title} · ${suffix}` : title
})
const canWriteBluetooth = computed(() => !!state.value?.bluetooth.available
  && !state.value.bluetooth.stale
  && (state.value.mode === 'demo' || state.value.bluetooth.writable === true))
const number = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2 })

function formatAudio(codec: string | null | undefined, rate: number | null | undefined, format?: string | null) {
  return [codec, rate && `${number.format(rate / 1000)} kHz`, format].filter(Boolean).join(' · ')
}

function controlStream(streams: BluetoothStream[], capability: 'volume_controllable' | 'mute_controllable') {
  const controllable = streams.filter(stream => stream[capability])
  return controllable.length === 1 ? controllable[0] : undefined
}

const rows = computed<MixerRow[]>(() => {
  const snapshot = state.value
  if (!snapshot) return []

  const sources: MixerRow[] = (['spotify', 'navidrome'] as const).map(id => {
    const source = snapshot.sources.find(item => item.id === id)
    return {
      target: { kind: 'source', id },
      name: sourceLabels[id].title,
      icon: sourceIcons[id],
      activity: sourceStatusLabels[source?.status ?? 'unavailable'],
      format: formatAudio(source?.audio.codec, source?.audio.sample_rate_hz),
      level: source?.volume ?? null,
      muted: source?.muted ?? null,
      canSetLevel: !!source?.capabilities.includes('volume'),
      canMute: !!source?.capabilities.includes('mute'),
    }
  })

  const devices: MixerRow[] = snapshot.bluetooth.devices.filter(item => item.connected).map(item => {
    const streams = snapshot.bluetooth.streams?.filter(stream => stream.device_id === item.id) ?? []
    const levelStream = controlStream(streams, 'volume_controllable')
    const muteStream = controlStream(streams, 'mute_controllable')
    const observation = streams.length === 1 ? streams[0] : undefined
    const active = streams.some(stream => stream.transport_active)
    const flow = streams.some(stream => stream.audio_flowing === true)
    return {
      target: { kind: 'device', id: item.id },
      name: item.name,
      icon: Bluetooth,
      activity: flow ? t.audioFlowing : active ? t.transportActive : t.connected,
      format: streams.length > 1 ? t.streamCount(streams.length) : formatAudio(observation?.codec, observation?.sample_rate_hz, observation?.format),
      level: (levelStream ?? observation)?.level ?? null,
      muted: (muteStream ?? observation)?.muted ?? null,
      canSetLevel: canWriteBluetooth.value && !!levelStream,
      canMute: canWriteBluetooth.value && !!muteStream,
      suppressed: streams.some(stream => stream.suppressed || snapshot.arbitration?.suppressed.includes(stream.id)),
    }
  })

  const { level, muted, controllable } = snapshot.master_volume
  return [...sources, ...devices, {
    target: { kind: 'master', id: 'master' },
    name: t.mixerMaster,
    icon: Usb,
    activity: snapshot.dac.status === 'running' ? t.dacRunning : snapshot.dac.status === 'idle' ? t.dacIdle : t.dacUnavailable,
    format: formatAudio(null, snapshot.dac.sample_rate_hz, snapshot.dac.format),
    level,
    muted,
    canSetLevel: controllable,
    canMute: controllable,
  }]
})

function setLevel(row: MixerRow, level: number) {
  if (!controlsAvailable.value || !row.canSetLevel) return
  const { target } = row
  if (target.kind === 'source') void player(target.id, 'volume', level)
  else if (target.kind === 'device') void device(target.id, 'volume', { level })
  else void master({ level })
}

function toggleMute(row: MixerRow) {
  if (!controlsAvailable.value || !row.canMute || row.muted === null) return
  const { target } = row
  const muted = !row.muted
  if (target.kind === 'source') void player(target.id, 'mute', muted)
  else if (target.kind === 'device') void device(target.id, 'mute', { muted })
  else void master({ muted })
}
</script>

<template>
  <details class="mixer panel">
    <summary class="mixer-summary">
      <SlidersHorizontal :size="19" aria-hidden="true" />
      <strong>{{ t.audioMixer }}</strong>
      <span v-if="policyName" class="mixer-policy">{{ policyName }}</span>
      <ChevronDown :size="17" class="mixer-arrow" aria-hidden="true" />
    </summary>
    <div class="mixer-content">
      <ul class="mixer-inputs">
        <li v-for="row in rows" :key="`${row.target.kind}:${row.target.id}`" class="mixer-row">
          <div class="mixer-input">
            <span class="mixer-icon"><component :is="row.icon" :size="18" aria-hidden="true" /></span>
            <div class="mixer-name">
              <strong>{{ row.name }}</strong>
              <small>{{ [row.activity, row.format, row.muted && t.mutedSource, row.suppressed && t.suppressed].filter(Boolean).join(' · ') }}</small>
            </div>
          </div>
          <div class="mixer-controls">
            <button type="button" class="icon-button"
              :aria-label="row.muted ? t.unmuteFor(row.name) : t.muteFor(row.name)"
              :disabled="!controlsAvailable || !row.canMute || row.muted === null"
              @click="toggleMute(row)">
              <VolumeX v-if="row.muted" :size="19" aria-hidden="true" />
              <Volume2 v-else :size="19" aria-hidden="true" />
            </button>
            <RangeSlider :label="t.volumeFor(row.name)" :value="row.level ?? 0"
              :value-text="row.level === null ? t.unknown : row.level + '%'"
              :maximum="100" :disabled="!controlsAvailable || !row.canSetLevel || row.level === null"
              @commit="setLevel(row, $event)" />
            <strong class="mixer-level">{{ row.level === null ? '—' : row.level + '%' }}</strong>
          </div>
        </li>
      </ul>
      <p v-if="state?.mixing || (arbitration?.managed && arbitration.policy !== 'exclusive')" class="mix-note">
        {{ t.gainNotice }}
      </p>
    </div>
  </details>
</template>

<style scoped>
.mixer { min-width: 0; }
.mixer-summary {
  min-height: 48px;
  padding: 8px 13px;
  display: flex;
  align-items: center;
  gap: 9px;
  cursor: pointer;
  border-radius: var(--radius);
  list-style: none;
}
.mixer-summary::-webkit-details-marker { display: none; }
.mixer-summary:hover { background: var(--surface-hover); }
.mixer-summary > svg { flex: none; color: var(--accent); }
.mixer-summary > strong { min-width: 0; }
.mixer-policy { color: var(--muted); font-size: .73rem; margin-left: auto; overflow-wrap: anywhere; }
.mixer-arrow { flex: none; margin-left: auto; }
.mixer-policy + .mixer-arrow { margin-left: 0; }
.mixer[open] .mixer-arrow { transform: rotate(180deg); }
.mixer-content { padding: 0 13px 10px; }
.mixer-inputs { list-style: none; margin: 0; padding: 0; }
.mixer-row {
  border-top: 1px solid var(--border);
  padding: 8px 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(140px, 1fr);
  align-items: center;
  gap: 4px 14px;
}
.mixer-input, .mixer-controls { display: flex; align-items: center; gap: 7px; min-width: 0; }
.mixer-icon {
  width: 33px;
  height: 33px;
  flex: none;
  display: grid;
  place-items: center;
  border-radius: 8px;
  background: #2b3323;
  color: var(--accent);
}
.mixer-name { min-width: 0; overflow-wrap: anywhere; font-size: .86rem; }
.mixer-name small { display: block; color: var(--muted); font-size: .72rem; margin-top: 2px; }
.mixer-controls :deep(.range) { flex: 1 1 0; min-width: 60px; min-height: 44px; }
.mixer-level { font-size: .75rem; min-width: 3.2em; text-align: right; font-variant-numeric: tabular-nums; }
.mix-note { font-size: .76rem; color: var(--muted); margin: 8px 0; }
@media (max-width: 550px), (max-width: 950px) and (max-height: 500px) and (orientation: landscape) {
  .mixer-row { grid-template-columns: minmax(0, 1fr); gap: 1px; }
  .mixer-controls { margin-left: -5px; }
}
</style>
