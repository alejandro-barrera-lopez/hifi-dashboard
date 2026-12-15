<script setup lang="ts">
import { ArrowRight, AudioWaveform, Bluetooth, ChevronDown, CircleDot, Cpu, Usb } from '@lucide/vue'
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useDashboard } from '../dashboard'
import { labels as t, sourceLabels } from '../strings'
import type { Source } from '../types'
import { sourceIcons } from './sourceIcons'

interface SignalInput {
  id: string
  name: string
  icon: typeof Usb
  codec: string | null
  bitrate: number | null
  rate: number | null
  pcm: string | null
  channels: number | null
  detail: Array<string | null>
}

const { state } = useDashboard()
const frequency = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2 })
const compact = ref(false)
const expanded = ref(false)
let media: MediaQueryList | undefined
function updateLayout() { compact.value = media?.matches ?? false }
onMounted(() => {
  media = window.matchMedia?.('(max-width: 740px), (max-width: 950px) and (max-height: 500px) and (orientation: landscape)')
  updateLayout()
  media?.addEventListener('change', updateLayout)
})
onUnmounted(() => media?.removeEventListener('change', updateLayout))

function formatRate(rate: number | null | undefined) {
  return rate ? `${frequency.format(rate / 1000)} kHz` : null
}

function formatChannels(channels: number | null | undefined) {
  if (channels === 1) return t.mono
  if (channels === 2) return t.stereo
  return channels ? `${channels} ch` : null
}

function sourceInput(source: Source): SignalInput {
  const { audio } = source
  return {
    id: source.id,
    name: sourceLabels[source.id].title,
    icon: sourceIcons[source.id],
    codec: audio.codec,
    bitrate: audio.bitrate_kbps,
    rate: audio.sample_rate_hz,
    pcm: audio.bit_depth ? `${audio.bit_depth} bits` : null,
    channels: audio.channels,
    detail: [source.volume === null ? null : `${t.inputGain} ${source.volume}%`, source.muted ? t.mutedSource : null],
  }
}

const inputs = computed<SignalInput[]>(() => {
  const snapshot = state.value
  if (!snapshot) return []
  const sources = snapshot.sources
    .filter(source => source.active && source.status === 'playing'
      && (source.id === 'spotify' || source.id === 'navidrome' || (source.id === 'bluetooth' && !snapshot.bluetooth.streams)))
    .map(sourceInput)

  const bluetooth = snapshot.bluetooth
  if (!bluetooth.available || bluetooth.stale) return sources

  for (const stream of bluetooth.streams ?? []) {
    if (!stream.transport_active && stream.audio_flowing !== true) continue
    const name = bluetooth.devices.find(device => device.id === stream.device_id)?.name ?? sourceLabels.bluetooth.title
    sources.push({
      id: stream.id,
      name,
      icon: Bluetooth,
      codec: stream.codec,
      bitrate: null,
      rate: stream.sample_rate_hz,
      pcm: stream.format,
      channels: stream.channels,
      detail: [
        'BlueALSA PCM',
        stream.transport_active ? t.transportActive : t.transportIdle,
        stream.audio_flowing === true ? t.audioFlowing : stream.audio_flowing === null ? t.noFlowReading : null,
        stream.level === null ? null : `${t.inputGain} ${stream.level}%`,
        stream.muted ? t.mutedSource : null,
        stream.suppressed || snapshot.arbitration?.suppressed.includes(stream.id) ? t.suppressed : null,
      ],
    })
  }
  return sources
})

const summary = computed(() => {
  const dac = state.value?.dac
  const dacState = dac?.status === 'running' ? t.dacRunning : dac?.status === 'idle' ? t.dacIdle : t.dacUnavailable
  if (inputs.value.length > 1) {
    return [t.activeInputs(inputs.value.length), state.value?.mixing === true ? t.mixActive : dacState].join(' · ')
  }
  const input = inputs.value[0]
  return [input?.codec, formatRate(input?.rate ?? dac?.sample_rate_hz), dacState].filter(Boolean).join(' · ')
})

const processing = computed(() => {
  const rate = state.value?.dac.sample_rate_hz
  const comparable = inputs.value.filter(input => input.rate && rate)
  const rates = comparable.some(input => input.rate !== rate) ? t.resampling
    : comparable.length > 0 && comparable.length === inputs.value.length ? t.ratesMatch : t.unverified
  const mixing = state.value?.mixing
  return [rates, mixing === true ? t.mixing : mixing === false ? t.noMixing : null].filter(Boolean).join(' · ')
})

const output = computed(() => {
  const dac = state.value?.dac
  const details = [formatRate(dac?.sample_rate_hz), dac?.format, formatChannels(dac?.channels)]
    .filter(Boolean).join(' · ')
  const bits = [
    dac?.transport_bits && `${dac.transport_bits} bits · ${t.transport}`,
    dac?.physical_bits && `${dac.physical_bits} bits · ${t.physical}`,
  ].filter(Boolean).join(' / ')
  return {
    name: dac?.name || 'DAC',
    detail: dac?.status === 'idle' ? t.inactive : details || t.unknown,
    bits,
  }
})

function describePcm(input: SignalInput) {
  return [formatRate(input.rate), input.pcm, formatChannels(input.channels)].filter(Boolean).join(' · ') || t.unknown
}

function describeEncoding(input: SignalInput) {
  return [input.codec, input.bitrate && `${input.bitrate} kbps`].filter(Boolean).join(' · ') || t.unknown
}
</script>

<template>
  <section class="path-panel panel" aria-labelledby="path-title">
    <button v-if="compact" type="button" class="path-summary" :aria-expanded="expanded"
      aria-controls="path-detail" @click="expanded = !expanded">
      <span><strong id="path-title">{{ t.path }}</strong><small>{{ summary }}</small></span>
      <ChevronDown :size="19" aria-hidden="true" />
    </button>
    <div v-else class="path-heading">
      <h2 id="path-title">{{ t.path }}</h2>
      <span class="path-tag"><span></span>{{ state?.mode === 'demo' ? t.simulated : t.noMeasurement }}</span>
    </div>
    <div id="path-detail" v-show="!compact || expanded">
      <ol class="path-stages">
        <li class="path-stage path-convergence">
          <ul v-if="inputs.length" class="path-inputs" :class="{ 'has-parallel-inputs': inputs.length > 1 }">
            <li v-for="input in inputs" :key="input.id" class="path-input">
              <div class="path-step">
                <div class="path-icon"><component :is="input.icon" :size="18" aria-hidden="true" /></div>
                <div class="path-label">
                  <div class="stage-label">{{ t.source }}</div>
                  <strong>{{ input.name }}</strong>
                  <small>{{ describeEncoding(input) }}</small>
                </div>
              </div>
              <ArrowRight :size="15" class="path-input-arrow" aria-hidden="true" />
              <div class="path-step">
                <div class="path-icon"><AudioWaveform :size="18" aria-hidden="true" /></div>
                <div class="path-label">
                  <div class="stage-label">{{ t.decoded }}</div>
                  <strong>{{ describePcm(input) }}</strong>
                  <small v-if="input.detail.some(Boolean)">{{ input.detail.filter(Boolean).join(' · ') }}</small>
                </div>
              </div>
            </li>
          </ul>
          <div v-else class="path-step">
            <div class="path-icon"><CircleDot :size="18" aria-hidden="true" /></div>
            <div class="path-label">
              <div class="stage-label">{{ t.source }}</div>
              <strong>{{ t.inactive }}</strong>
            </div>
          </div>
          <ArrowRight :size="15" class="path-arrow" aria-hidden="true" />
        </li>
        <li class="path-stage">
          <div class="path-step">
            <div class="path-icon"><Cpu :size="18" aria-hidden="true" /></div>
            <div class="path-label">
              <div class="stage-label">{{ t.processing }}</div>
              <strong>PipeWire</strong>
              <small>{{ processing }}</small>
            </div>
          </div>
          <ArrowRight :size="15" class="path-arrow" aria-hidden="true" />
        </li>
        <li class="path-stage">
          <div class="path-step">
            <div class="path-icon"><Usb :size="18" aria-hidden="true" /></div>
            <div class="path-label">
              <div class="stage-label">{{ t.output }}</div>
              <strong>{{ output.name }}</strong>
              <small>{{ output.detail }}</small>
              <small v-if="output.bits">{{ output.bits }}</small>
            </div>
          </div>
        </li>
      </ol>
      <p class="path-notice">{{ t.pathNotice }}</p>
    </div>
  </section>
</template>

<style scoped>
.path-panel { padding: clamp(16px, 2.4vw, 25px); min-width: 0; }
.path-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.path-heading h2 { margin: 0; font-size: 1.22rem; letter-spacing: -.025em; }
.path-tag { color: var(--muted); font-size: .73rem; font-weight: 700; display: flex; align-items: center; gap: 7px; }
.path-tag span { width: 7px; height: 7px; border: 1px solid var(--accent); border-radius: 50%; }
.path-stages { display: grid; grid-template-columns: minmax(0, 2.15fr) repeat(2, minmax(0, 1fr)); padding: 0; margin: 17px 0 0; gap: 23px; list-style: none; }
.path-stage { position: relative; min-width: 0; }
.path-inputs { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; height: 100%; }
.path-inputs.has-parallel-inputs { position: relative; padding-right: 8px; }
.path-inputs.has-parallel-inputs::after { content: ''; position: absolute; top: 16%; bottom: 16%; right: 0; border-right: 1px solid #6c765f; }
.path-input { display: grid; grid-template-columns: minmax(0, 1fr) 15px minmax(0, 1fr); align-items: center; gap: 5px; }
.has-parallel-inputs .path-input { position: relative; }
.has-parallel-inputs .path-input::after { content: ''; position: absolute; top: 50%; right: -8px; width: 8px; border-top: 1px solid #6c765f; }
.path-step { min-height: 100%; padding: 12px 10px; background: #141512; border: 1px solid var(--border); border-radius: 12px; display: flex; align-items: flex-start; gap: 9px; }
.path-icon { display: grid; place-items: center; width: 32px; height: 32px; flex: none; border-radius: 8px; background: #252c1c; color: var(--accent); }
.path-label { line-height: 1.35; min-width: 0; overflow-wrap: anywhere; }
.stage-label { color: var(--muted); font-size: .67rem; text-transform: uppercase; letter-spacing: .04em; font-weight: 750; margin-bottom: 4px; }
.path-label strong { display: block; font-size: .82rem; }
.path-label small { display: block; color: var(--muted); margin-top: 4px; font-size: .7rem; }
.path-input-arrow, .path-arrow { color: #777e6c; }
.path-arrow { position: absolute; top: calc(50% - 7px); right: -19px; }
.path-notice { margin: 13px 0 0; font-size: .75rem; color: var(--muted); }
.path-summary { width: 100%; padding: 8px 11px; min-height: 56px; gap: 9px; display: flex; align-items: center; justify-content: space-between; border: 0; background: transparent; text-align: left; color: var(--text); border-radius: 9px; }
.path-summary strong, .path-summary small { display: block; }
.path-summary small { color: var(--muted); margin-top: 3px; }
.path-summary svg { flex: none; }
.path-summary[aria-expanded="true"] svg { transform: rotate(180deg); }
@media (min-width: 741px) and (max-width: 1180px) {
  .path-stages { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px 24px; }
  .path-convergence { grid-column: 1 / -1; }
  .path-convergence > .path-arrow { top: auto; right: auto; bottom: -17px; left: 21%; transform: rotate(90deg); }
}
@media (max-width: 740px), (max-width: 950px) and (max-height: 500px) and (orientation: landscape) {
  .path-panel { padding: 4px; border-radius: 12px; }
  #path-detail { padding: 0 9px 10px; }
  .path-stages { grid-template-columns: minmax(0, 1fr); gap: 22px; }
  .path-arrow, .path-convergence > .path-arrow { top: auto; right: auto; bottom: -19px; left: 18px; transform: rotate(90deg); }
  .path-convergence { grid-column: auto; }
  .path-input .path-step { padding: 9px 7px; }
  .path-input .path-icon { display: none; }
}
</style>
