import { computed, nextTick, ref, shallowRef } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import MixerPanel from './components/MixerPanel.vue'
import PlayerCard from './components/PlayerCard.vue'
import SignalPath from './components/SignalPath.vue'
import type { Dashboard } from './dashboard'
import { formatTime, playbackPosition } from './playback'
import { element, renderDashboard } from './renderDashboard.testSupport'
import type { BluetoothStream, Snapshot, Source } from './types'
import SettingsView from './views/SettingsView.vue'

const track = {
  title: 'Nightfall', artists: ['The Quiet Hours'], album: 'After the Light',
  artwork: '/artwork/nightfall.webp', duration_ms: 200_000,
}
const spotify: Source = {
  id: 'spotify', status: 'playing', active: true, track, position_ms: 42_000, volume: 74,
  capabilities: ['play', 'pause', 'next', 'previous', 'volume', 'seek', 'select'],
  audio: { codec: 'FLAC', sample_rate_hz: 44_100, bit_depth: 16, channels: 2, bitrate_kbps: null },
}
const navidrome: Source = {
  ...spotify, id: 'navidrome', status: 'paused', active: false, position_ms: 0,
  track: { ...track, title: 'Low Tide' },
  audio: { codec: null, sample_rate_hz: null, bit_depth: null, channels: null, bitrate_kbps: null },
}

function fixture() {
  const snapshot: Snapshot = {
    mode: 'demo', device_name: 'Demo', device_id: 'demo', observed_at: '2026-01-01T10:00:00Z',
    active_source: 'spotify', selected_source: 'spotify', overlapping_sources: [],
    sources: [spotify, navidrome],
    master_volume: { level: 45, muted: false, controllable: true },
    dac: {
      name: 'Behringer UMC202HD', status: 'running', format: 'S32_LE',
      sample_rate_hz: 48_000, channels: 2, transport_bits: 32, physical_bits: 24,
    },
    mixing: null,
    health: {
      services: [],
      resources: { scope: 'simulated', cpu_percent: 5, memory_percent: 36, disk_percent: 30 },
    },
    bluetooth: { available: true, devices: [], pairing_expires_at: null },
  }
  const state = shallowRef<Snapshot | null>(snapshot)
  return {
    state,
    canControl: computed(() => state.value?.mode === 'demo'),
    selectedSource: computed(() => state.value?.selected_source ?? null),
    selectSource: vi.fn(),
    clock: ref(2000), receivedAt: ref(1000),
    pending: ref(false), connected: ref(true), loading: ref(false), error: ref(''),
    player: vi.fn(async () => true),
    master: vi.fn(async () => true),
    pair: vi.fn(async () => true),
    device: vi.fn(async () => true),
    setPolicy: vi.fn(async () => true),
    refresh: vi.fn(async () => {}),
  } satisfies Dashboard
}

function setRange(root: ParentNode, label: string, value: number) {
  const input = element<HTMLInputElement>(root, `input[aria-label="${label}"]`)
  input.value = String(value)
  input.dispatchEvent(new Event('input'))
  input.dispatchEvent(new Event('change'))
}

describe('playback display', () => {
  it('only extrapolates while playing and never exceeds track duration', () => {
    expect(playbackPosition(1200, 2000, true, 250)).toBe(1450)
    expect(playbackPosition(1200, 2000, false, 250)).toBe(1200)
    expect(playbackPosition(1200, 2000, true, 1000)).toBe(2000)
    expect(formatTime(59_124)).toBe('0:59')
    expect(formatTime(null)).toBe('—')
  })

  it('uses the player and master controls independently', async () => {
    const dashboard = fixture()
    const wrapper = renderDashboard(PlayerCard, dashboard)
    expect(element(wrapper, 'h2').textContent).toBe('Nightfall')
    element(wrapper, 'button[aria-label="Pausar"]').click()
    expect(dashboard.player).toHaveBeenLastCalledWith('spotify', 'pause', undefined)
    setRange(wrapper, 'Posición de reproducción', 120_000)
    expect(dashboard.player).toHaveBeenLastCalledWith('spotify', 'seek', 120_000)
    setRange(wrapper, 'Volumen de la fuente', 83)
    expect(dashboard.player).toHaveBeenLastCalledWith('spotify', 'volume', 83)
    setRange(wrapper, 'Volumen principal', 62)
    expect(dashboard.master).toHaveBeenLastCalledWith({ level: 62 })
    element(wrapper, 'button[aria-label="Silenciar"]').click()
    expect(dashboard.master).toHaveBeenLastCalledWith({ muted: true })
  })

  it('renders observations but disables mutations in live mode and when disconnected', async () => {
    const dashboard = fixture()
    const snapshot = dashboard.state.value!
    dashboard.state.value = {
      ...snapshot, mode: 'live',
      sources: [{ ...spotify, capabilities: [] }, navidrome],
      master_volume: { ...snapshot.master_volume, controllable: false },
    }
    const wrapper = renderDashboard(PlayerCard, dashboard)
    expect(element(wrapper, 'h2').textContent).toBe('Nightfall')
    expect(element(wrapper, 'input[aria-label="Volumen principal"]').hasAttribute('disabled')).toBe(true)
    expect(element(wrapper, 'button[aria-label="Pausar"]').hasAttribute('disabled')).toBe(true)

    dashboard.connected.value = false
    dashboard.state.value = snapshot
    await nextTick()
    expect(element(wrapper, 'button[aria-label="Pausar"]').hasAttribute('disabled')).toBe(true)
    expect(dashboard.player).not.toHaveBeenCalled()
  })

  it('keeps the active signal path when the user selects a different source', () => {
    const dashboard = fixture()
    dashboard.state.value = { ...dashboard.state.value!, selected_source: 'navidrome' }
    const wrapper = renderDashboard(SignalPath, dashboard)
    expect(wrapper.textContent).toContain('Spotify Connect')
    expect(wrapper.textContent).not.toContain('Navidrome')
    expect(wrapper.textContent).toContain('Posible remuestreo')
    expect(wrapper.textContent).toContain('S32_LE')
    expect(wrapper.textContent).toContain('24 bits · capacidad física')
    expect(wrapper.textContent).toContain('Datos simulados')
  })
})

function bluetoothMix(): Snapshot['bluetooth'] {
  const phonePcm: BluetoothStream = {
    id: 'pcm-phone', device_id: 'phone', transport_active: true, audio_flowing: null,
    codec: 'AAC', sample_rate_hz: 48_000, channels: 2, format: 'S16_LE', delay_ms: null,
    level: 44, muted: false, volume_controllable: true, mute_controllable: true,
  }
  return {
    available: true, writable: true, pairing_expires_at: null,
    devices: [
      { id: 'phone', name: 'Teléfono', connected: true, trusted: true, paired: true },
      { id: 'laptop', name: 'Portátil', connected: true, trusted: true, paired: true },
    ],
    streams: [
      phonePcm,
      { ...phonePcm, id: 'pcm-laptop', device_id: 'laptop', codec: 'SBC', audio_flowing: true, level: 62, volume_controllable: false, mute_controllable: false },
    ],
  }
}

describe('unified mixer', () => {
  it('changes each supported input independently and withholds unsupported Bluetooth controls', () => {
    const dashboard = fixture()
    dashboard.state.value = { ...dashboard.state.value!, bluetooth: bluetoothMix() }
    const wrapper = renderDashboard(MixerPanel, dashboard)
    setRange(wrapper, 'Volumen de Teléfono', 35)
    expect(dashboard.device).toHaveBeenLastCalledWith('phone', 'volume', { level: 35 })
    element(wrapper, 'button[aria-label="Silenciar Teléfono"]').click()
    expect(dashboard.device).toHaveBeenLastCalledWith('phone', 'mute', { muted: true })
    expect(element<HTMLInputElement>(wrapper, 'input[aria-label="Volumen de Portátil"]').disabled).toBe(true)
    expect(element<HTMLButtonElement>(wrapper, 'button[aria-label="Silenciar Portátil"]').disabled).toBe(true)
    setRange(wrapper, 'Volumen de Spotify Connect', 57)
    expect(dashboard.player).toHaveBeenLastCalledWith('spotify', 'volume', 57)
    setRange(wrapper, 'Volumen de Salida principal', 24)
    expect(dashboard.master).toHaveBeenLastCalledWith({ level: 24 })
  })

  it('disables ambiguous device controls and stale telemetry writes', async () => {
    const dashboard = fixture()
    const bluetooth = bluetoothMix()
    const streams = bluetooth.streams!
    dashboard.state.value = { ...dashboard.state.value!, bluetooth: { ...bluetooth, streams: [...streams, { ...streams[0], id: 'second-phone-pcm' }] } }
    const wrapper = renderDashboard(MixerPanel, dashboard)
    const phone = element<HTMLInputElement>(wrapper, 'input[aria-label="Volumen de Teléfono"]')
    expect(phone.disabled).toBe(true)
    dashboard.state.value = { ...dashboard.state.value!, bluetooth: { ...bluetooth, stale: true } }
    await nextTick()
    expect(phone.disabled).toBe(true)
    expect(dashboard.device).not.toHaveBeenCalled()
  })
})

describe('parallel signal paths', () => {
  it('lists streams by device and keeps decoded PCM and observed mixing separate', () => {
    const dashboard = fixture()
    dashboard.state.value = { ...dashboard.state.value!, bluetooth: bluetoothMix(), mixing: true }
    const wrapper = renderDashboard(SignalPath, dashboard)
    expect(wrapper.querySelectorAll('.path-input')).toHaveLength(3)
    expect(wrapper.textContent).toContain('Teléfono')
    expect(wrapper.textContent).toContain('Portátil')
    expect(wrapper.textContent).toContain('AAC')
    expect(wrapper.textContent).toContain('S16_LE')
    expect(wrapper.textContent).toContain('Transporte activo')
    expect(wrapper.textContent).toContain('Flujo de audio sin verificar')
    expect(wrapper.textContent).toContain('Flujo de audio detectado')
    expect(wrapper.textContent).toContain('Mezcla detectada')
  })
})

describe('playback policy settings', () => {
  it('shows pending activation and submits only an available policy', () => {
    const dashboard = fixture()
    dashboard.state.value = {
      ...dashboard.state.value!,
      arbitration: { policy: 'exclusive', available_policies: ['mix_all'], managed: false, status: 'standby', suppressed: [], detail: 'bluetooth_arbitration_unverified' },
    }
    const wrapper = renderDashboard(SettingsView, dashboard)
    const available = wrapper.querySelectorAll<HTMLButtonElement>('.policy-option')
    expect(wrapper.textContent).toContain('Control de políticas en espera')
    expect(wrapper.textContent).toContain('requiere validación con este equipo')
    expect(available[0].disabled).toBe(true)
    expect(available[1].disabled).toBe(true)
    expect(available[2].disabled).toBe(false)
    available[2].click()
    expect(dashboard.setPolicy).toHaveBeenCalledOnce()
    expect(dashboard.setPolicy).toHaveBeenCalledWith('mix_all')
  })
})
