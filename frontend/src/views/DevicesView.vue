<script setup lang="ts">
import { Bluetooth, Check, Plus, Smartphone, Trash2, Volume2, VolumeX } from '@lucide/vue'
import { computed, nextTick, ref, watch } from 'vue'
import RangeSlider from '../components/RangeSlider.vue'
import { useDashboard } from '../dashboard'
import type { BluetoothStream } from '../types'
import { deviceText as text } from './detailStrings'

const pairingSeconds = 120
const { state, clock, receivedAt, connected, pending, canControl, pair, device } = useDashboard()
const bluetooth = computed(() => state.value?.bluetooth)
const available = computed(() => Boolean(bluetooth.value?.available))
const isDemo = computed(() => state.value?.mode === 'demo')
const hasManagement = computed(() => available.value && !bluetooth.value?.stale && canControl.value
  && (isDemo.value || bluetooth.value?.writable === true))
const canManage = computed(() => hasManagement.value && connected.value && !pending.value)
const pairingUnavailable = computed(() => {
  if (isDemo.value || !available.value) return ''
  if (!bluetooth.value?.controller?.available) return text.controllerUnavailable
  if (bluetooth.value.controller.powered === false) return text.controllerOff
  if (bluetooth.value.controller.powered !== true) return text.controllerUnknown
  return ''
})
const canStartPairing = computed(() => canManage.value && !pairingUnavailable.value)
const controllerName = computed(() => bluetooth.value?.controller?.alias || state.value?.device_name || '')
const remaining = computed(() => {
  const expiresAt = Date.parse(bluetooth.value?.pairing_expires_at ?? '')
  const observedAt = Date.parse(state.value?.observed_at ?? '')
  if (!Number.isFinite(expiresAt) || !Number.isFinite(observedAt)) return 0
  const elapsed = Math.max(0, clock.value - receivedAt.value)
  const seconds = Math.ceil((expiresAt - observedAt - elapsed) / 1000)
  return Math.max(0, Math.min(pairingSeconds, seconds))
})
const pairingOpen = computed(() => remaining.value > 0)
const confirmation = computed(() => pairingOpen.value && hasManagement.value ? bluetooth.value?.confirmation : null)
const suppressed = computed(() => new Set(state.value?.arbitration?.suppressed ?? []))
const countdown = computed(() => {
  const minutes = Math.floor(remaining.value / 60)
  const seconds = String(remaining.value % 60).padStart(2, '0')
  return `${minutes}:${seconds}`
})
const deviceRows = computed(() => {
  const grouped = new Map<string, BluetoothStream[]>()
  for (const stream of bluetooth.value?.streams ?? []) {
    const streams = grouped.get(stream.device_id)
    if (streams) streams.push(stream)
    else grouped.set(stream.device_id, [stream])
  }
  return (bluetooth.value?.devices ?? []).map(item => {
    const streams = grouped.get(item.id) ?? []
    return {
      item,
      streams,
      transport: streams.some(stream => stream.transport_active),
      controllable: item.connected && streams.length === 1 ? streams[0] : undefined,
    }
  })
})
const numberFormat = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2 })

function pcmDetails(stream: BluetoothStream) {
  return [
    stream.sample_rate_hz ? `${numberFormat.format(stream.sample_rate_hz / 1000)} kHz` : '',
    stream.channels ? `${stream.channels} ch` : '',
    stream.format,
  ].filter(Boolean).join(' · ')
}

function confirmPairing(accept: boolean) {
  if (confirmation.value) {
    void pair('confirm', { confirmation_id: confirmation.value.id, accept })
  }
}

const forgetId = ref<string | null>(null)
const forgetDialog = ref<HTMLDialogElement | null>(null)
const forgetFailed = ref(false)
const pairedHeading = ref<HTMLHeadingElement | null>(null)
const pairingControls = ref<HTMLDivElement | null>(null)
const forgetDevice = computed(() => bluetooth.value?.devices.find((item) => item.id === forgetId.value))

watch(pairingOpen, async () => {
  if (pairingControls.value?.contains(document.activeElement)) {
    await nextTick()
    pairingControls.value?.querySelector('button')?.focus()
  }
})

async function askToForget(id: string) {
  forgetFailed.value = false
  forgetId.value = id
  await nextTick()
  forgetDialog.value?.showModal()
}

async function confirmForget() {
  const target = forgetDevice.value
  if (!target) return
  if (await device(target.id, 'forget')) {
    forgetDialog.value?.close()
    await nextTick()
    pairedHeading.value?.focus()
  } else {
    forgetFailed.value = true
  }
}
</script>

<template>
  <div class="devices-view">
    <header class="page-heading">
      <h1>{{ text.title }}</h1>
      <p>{{ text.description }}</p>
    </header>

    <section class="panel pairing-panel" aria-labelledby="guest-pairing-title">
      <div class="pairing-icon" aria-hidden="true"><Bluetooth :size="29" /></div>
      <div class="pairing-content">
        <div class="pairing-heading">
          <h2 id="guest-pairing-title">{{ text.guestTitle }}</h2>
          <span v-if="available && isDemo" class="mode-label">{{ text.simulated }}</span>
          <span v-else-if="bluetooth?.stale" class="mode-label mode-label-muted">{{ text.stale }}</span>
          <span v-else-if="!available" class="mode-label mode-label-muted">{{ text.unavailable }}</span>
        </div>
        <p v-if="bluetooth?.stale">{{ text.staleDescription }}</p>
        <p v-else-if="!available">{{ text.guestUnavailable }}</p>
        <p v-else-if="pairingOpen">{{ text.guestOpen(controllerName) }}</p>
        <p v-else-if="pairingUnavailable">{{ pairingUnavailable }}</p>
        <p v-else-if="!canControl">{{ text.operatorRequired }}</p>
        <p v-else-if="!hasManagement">{{ text.readOnly }}</p>
        <p v-else>{{ text.guestClosed }}</p>
      </div>

      <div v-if="available" ref="pairingControls" class="pairing-controls">
        <div class="pairing-status" aria-live="polite">
          <span class="pairing-dot" :class="{ 'pairing-dot-active': pairingOpen }" aria-hidden="true" />
          <span>{{ pairingOpen ? text.pairingOpen : text.pairingClosed }}</span>
          <time v-if="pairingOpen" class="countdown" :datetime="`PT${remaining}S`" aria-live="off" role="timer">{{ countdown }}</time>
        </div>
        <progress v-if="pairingOpen" :value="remaining" :max="pairingSeconds" :aria-label="text.pairingTimer" />
        <section v-if="confirmation" class="pairing-confirmation" aria-labelledby="pairing-confirmation-title">
          <div role="status">
            <h3 id="pairing-confirmation-title">{{ text.confirmation }}</h3>
            <p>{{ confirmation.passkey == null ? text.authorizeDevice(confirmation.name) : text.compareCode(confirmation.name) }}</p>
            <p v-if="confirmation.passkey != null" class="passkey" :aria-label="text.passkey">{{ String(confirmation.passkey).padStart(6, '0') }}</p>
          </div>
          <div class="device-actions">
            <button type="button" class="device-button" :disabled="!canManage" @click="confirmPairing(false)">{{ text.reject }}</button>
            <button type="button" class="device-button device-button-primary" :disabled="!canManage" @click="confirmPairing(true)">{{ text.confirm }}</button>
          </div>
        </section>
        <div class="device-actions">
          <template v-if="pairingOpen">
            <button type="button" class="device-button" :disabled="!canManage" @click="pair('cancel')">
              {{ text.cancel }}
            </button>
            <button v-if="isDemo && !confirmation" type="button" class="device-button" :disabled="!canManage" @click="pair('simulate_request')">
              {{ text.simulateRequest }}
            </button>
            <button v-if="isDemo && !confirmation" type="button" class="device-button device-button-primary" :disabled="!canManage" @click="pair('simulate')">
              {{ text.simulate }}
            </button>
          </template>
          <button v-else type="button" class="device-button device-button-primary" :disabled="!canStartPairing" @click="pair('start')">
            <Plus :size="17" aria-hidden="true" />{{ text.start }}
          </button>
        </div>
      </div>
    </section>

    <section class="device-list" aria-labelledby="paired-devices-title">
      <h2 id="paired-devices-title" ref="pairedHeading" tabindex="-1">{{ text.pairedTitle }}</h2>
      <ul v-if="available && deviceRows.length" class="panel device-rows">
        <li v-for="{ item, streams, transport, controllable } in deviceRows" :key="item.id" class="device-row">
          <div class="phone-icon" aria-hidden="true"><Smartphone :size="22" /></div>
          <div class="device-meta">
            <h3>{{ item.name }}</h3>
            <div class="device-status">
              <span :class="{ 'connected-label': item.connected }">{{ item.connected ? text.connected : text.disconnected }}</span>
              <span v-if="item.paired">{{ text.paired }}</span>
              <span v-if="item.trusted" class="trusted-label"><Check :size="13" aria-hidden="true" />{{ text.trusted }}</span>
              <span v-if="item.connected && !streams.length">{{ text.noTransport }}</span>
            </div>
          </div>
          <div class="device-actions">
            <button type="button" class="device-button" :aria-label="text.actionForDevice(item.connected ? text.disconnect : text.connect, item.name)" :disabled="!canManage" @click="device(item.id, item.connected ? 'disconnect' : 'connect')">
              {{ item.connected ? text.disconnect : text.connect }}
            </button>
            <button type="button" class="device-button" :aria-label="text.actionForDevice(item.trusted ? text.untrust : text.trust, item.name)" :disabled="!canManage" @click="device(item.id, item.trusted ? 'untrust' : 'trust')">
              {{ item.trusted ? text.untrust : text.trust }}
            </button>
            <button v-if="isDemo && item.connected" type="button" class="device-button" :aria-label="text.actionForDevice(transport ? text.stopDemo : text.playDemo, item.name)" :disabled="!canManage" @click="device(item.id, transport ? 'simulate_stop' : 'simulate_play')">
              {{ transport ? text.stopDemo : text.playDemo }}
            </button>
            <button v-if="!isDemo && item.connected && item.can_pause" type="button" class="device-button" :aria-label="text.actionForDevice(text.pause, item.name)" :disabled="!canManage" @click="device(item.id, 'pause')">
              {{ text.pause }}
            </button>
            <button type="button" class="device-button device-button-forget" :aria-label="text.actionForDevice(text.forget, item.name)" :disabled="!canManage" @click="askToForget(item.id)">
              <Trash2 :size="16" aria-hidden="true" />{{ text.forget }}
            </button>
          </div>
          <div v-if="streams.length" class="device-audio" role="group" :aria-label="text.deviceAudio(item.name)">
            <ul class="device-streams">
              <li v-for="stream in streams" :key="stream.id" class="device-stream">
                <div class="stream-format">
                  <strong>{{ stream.codec || text.streamUnavailable }}</strong>
                  <span v-if="pcmDetails(stream)">{{ text.decodedPcm }} {{ pcmDetails(stream) }}</span>
                  <span v-if="stream.delay_ms != null">{{ text.delay }} {{ numberFormat.format(stream.delay_ms) }} ms</span>
                </div>
                <div class="stream-status">
                  <span>{{ stream.transport_active ? text.activeTransport : text.idleTransport }}</span>
                  <span v-if="stream.audio_flowing === true">{{ text.flowing }}</span>
                  <span v-else-if="stream.audio_flowing === false && stream.transport_active">{{ text.notFlowing }}</span>
                  <span v-if="suppressed.has(stream.id)" class="stream-suppressed">{{ text.suppressed }}</span>
                  <span v-if="stream.muted === true">{{ text.muted }}</span>
                  <span v-if="stream.level != null && !(controllable?.volume_controllable)">{{ stream.level }}%</span>
                </div>
              </li>
            </ul>
            <div v-if="controllable" class="device-volume">
              <button
                v-if="controllable.mute_controllable && controllable.muted != null"
                type="button" class="icon-button"
                :aria-label="text.actionForDevice(controllable.muted ? text.unmute : text.mute, item.name)"
                :title="controllable.muted ? text.unmute : text.mute"
                :disabled="!canManage"
                @click="device(item.id, 'mute', { muted: !controllable.muted })"
              >
                <VolumeX v-if="controllable.muted" :size="18" aria-hidden="true" />
                <Volume2 v-else :size="18" aria-hidden="true" />
              </button>
              <label v-if="controllable.volume_controllable && controllable.level != null" class="device-volume-level">
                <span>{{ text.volume }}</span>
                <RangeSlider :label="text.actionForDevice(text.volume, item.name)" :value="controllable.level"
                  :maximum="100" :value-text="controllable.level + '%'" :disabled="!canManage"
                  @commit="device(item.id, 'volume', { level: $event })" />
                <span class="device-percent">{{ controllable.level }}%</span>
              </label>
            </div>
          </div>
        </li>
      </ul>
      <p v-else class="panel empty-devices">{{ available ? text.noDevices : text.devicesUnavailable }}</p>
    </section>

    <dialog ref="forgetDialog" class="panel forget-dialog" aria-labelledby="forget-title" aria-describedby="forget-description" @close="forgetId = null">
      <h2 id="forget-title">{{ text.forgetTitle(forgetDevice?.name ?? '') }}</h2>
      <p id="forget-description">{{ text.forgetDescription }}</p>
      <p v-if="forgetFailed" class="forget-error" role="alert">{{ text.forgetFailed }}</p>
      <div class="device-actions">
        <button type="button" class="device-button" autofocus @click="forgetDialog?.close()">{{ text.cancel }}</button>
        <button type="button" class="device-button device-button-danger" :disabled="!canManage || !forgetDevice" @click="confirmForget">
          {{ text.forget }}
        </button>
      </div>
    </dialog>
  </div>
</template>

<style scoped>
.devices-view {
  display: grid;
  gap: 24px;
}

.devices-view h2, .devices-view h3, .devices-view p { margin: 0; }
.devices-view h2 { font-size: 1.15rem; letter-spacing: -.025em; }
.devices-view p { color: var(--muted); line-height: 1.55; }

.pairing-panel {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: start;
  gap: 18px;
  padding: clamp(18px, 3vw, 30px);
  background: linear-gradient(120deg, #1d272c, transparent 75%), var(--surface);
}

.pairing-icon, .phone-icon {
  display: grid;
  place-items: center;
  width: 52px;
  height: 52px;
  border-radius: 14px;
}

.pairing-icon { color: #a7d0fb; background: #294151; }
.pairing-content { align-self: center; display: grid; gap: 6px; }
.pairing-heading { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }

.mode-label {
  border: 1px solid #53677c;
  border-radius: 999px;
  padding: 3px 8px;
  font-size: .73rem;
  font-weight: 650;
  color: #b6d2e8;
  white-space: nowrap;
}

.mode-label-muted { border-color: var(--border); color: var(--muted); }
.pairing-controls { grid-column: 2; min-width: 0; display: grid; justify-items: start; gap: 12px; }
.pairing-status { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; color: var(--muted); font-size: .85rem; }
.pairing-dot { background: currentColor; width: 7px; height: 7px; border-radius: 50%; }
.pairing-dot-active { color: #a7d0fb; }
.countdown { color: var(--text); font-weight: 700; font-variant-numeric: tabular-nums; }
.pairing-confirmation { display: grid; gap: 10px; padding: 14px; border: 1px solid #53677c; border-radius: 12px; background: #222d34; overflow-wrap: anywhere; }
.pairing-confirmation h3 { font-size: .96rem; }
.pairing-confirmation p { margin-top: 5px; font-size: .86rem; }
.pairing-confirmation .passkey { color: var(--text); font: 700 1.65rem/1.3 monospace; letter-spacing: .16em; }

progress {
  display: block;
  appearance: none;
  width: min(100%, 215px);
  height: 4px;
  overflow: hidden;
  border: 0;
  border-radius: 999px;
  background: #30404b;
  accent-color: #a7d0fb;
}

progress::-webkit-progress-bar { background: #30404b; }
progress::-webkit-progress-value { background: #a7d0fb; }
progress::-moz-progress-bar { background: #a7d0fb; }
.device-list { display: grid; gap: 12px; }
.device-rows { list-style: none; margin: 0; padding: 0 clamp(16px, 3vw, 26px); }

.device-row {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 14px;
  padding: 17px 0;
}

.device-row + .device-row { border-top: 1px solid var(--border); }
.phone-icon { width: 44px; height: 44px; color: #a7d0fb; background: #222d34; }
.device-meta { min-width: 0; overflow-wrap: anywhere; }
.device-meta h3 { font-size: 1rem; }
.device-status { display: flex; flex-wrap: wrap; align-items: center; gap: 3px 12px; margin-top: 4px; color: var(--muted); font-size: .79rem; }
.connected-label { color: var(--accent); }
.trusted-label { display: inline-flex; align-items: center; gap: 3px; }
.device-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.device-row > .device-actions { max-width: 430px; }
.device-audio { grid-column: 2 / -1; display: grid; gap: 7px; min-width: 0; }
.device-streams { display: grid; gap: 7px; list-style: none; margin: 0; padding: 0; }
.device-stream { display: grid; gap: 5px; padding: 9px 11px; border-radius: 9px; background: #22282a; }
.stream-format, .stream-status { display: flex; flex-wrap: wrap; gap: 4px 11px; overflow-wrap: anywhere; font-size: .8rem; }
.stream-format span, .stream-status { color: var(--muted); }
.stream-format strong { color: #b6d2e8; }
.stream-status .stream-suppressed { color: #efc584; }
.device-volume { display: flex; align-items: end; gap: 6px; min-width: 0; }
.device-volume-level { flex: 1; display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; column-gap: 8px; color: var(--muted); font-size: .79rem; }
.device-volume-level > span:first-child { grid-column: 1 / -1; }
.device-volume-level .range { min-height: 44px; }
.device-percent { color: var(--text); font-variant-numeric: tabular-nums; }

.device-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 44px;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 7px 12px;
  background: var(--surface-hover);
  color: var(--text);
  font: inherit;
  font-size: .83rem;
  font-weight: 650;
  cursor: pointer;
  text-align: center;
}

.device-button:hover:not(:disabled) { border-color: var(--muted); }
.device-button:disabled { opacity: .5; cursor: default; }
.device-button-primary { border-color: #a7d0fb; background: #a7d0fb; color: #102537; }
.device-button-primary:hover:not(:disabled) { border-color: #e4f0ff; background: #c1e0ff; }
.device-button-forget { color: var(--muted); background: transparent; }
.device-button-forget:hover:not(:disabled) { color: #ffb9b9; border-color: #bf7777; }
.empty-devices { padding: 20px; }

.forget-dialog {
  max-width: min(calc(100vw - 32px), 410px);
  padding: 23px;
  background: var(--surface);
  color: var(--text);
  overflow-wrap: anywhere;
}

.forget-dialog::backdrop { background: rgb(0 0 0 / 65%); }
.forget-dialog p { margin: 9px 0 20px; }
.forget-dialog .forget-error { color: #ffb9b9; }
.forget-dialog .device-actions { justify-content: flex-end; }
.device-button-danger { border-color: #ffb9b9; background: #ffb9b9; color: #431919; }

@media (max-width: 800px) {
  .device-row { grid-template-columns: auto minmax(0, 1fr); gap: 11px; }
  .device-row .device-actions, .device-audio { grid-column: 1 / -1; }
}

@media (max-width: 600px) {
  .pairing-controls { grid-column: 1 / -1; }
}
</style>
