// @vitest-environment jsdom

import { computed, nextTick, ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { element, renderDashboard } from '../renderDashboard.testSupport'
import type { BluetoothStream, Snapshot } from '../types'
import DevicesView from './DevicesView.vue'
import SystemView from './SystemView.vue'

const observedAt = '2026-01-01T00:00:00Z'
const fixtureDevice = { id: 'guest-1', name: 'Teléfono de prueba', trusted: false, paired: true, connected: true }
const laptop = { id: 'laptop', name: 'Portátil', trusted: true, paired: true, connected: true }
const pcm: BluetoothStream = {
  id: 'pcm-1', device_id: 'guest-1', codec: 'SBC', transport_active: true, audio_flowing: null,
  sample_rate_hz: 48_000, channels: 2, format: 'S16_LE', delay_ms: 131,
  level: 37, muted: false, volume_controllable: true, mute_controllable: true,
}

function demoDashboard() {
  const operator = ref(true)
  return {
    state: ref<Snapshot>({
      mode: 'demo',
      device_name: 'HiFi Audio',
      device_id: 'demo',
      observed_at: observedAt,
      active_source: null,
      selected_source: null,
      overlapping_sources: [],
      sources: [],
      master_volume: { level: null, muted: null, controllable: false },
      dac: {
        name: 'Behringer UMC202HD', status: 'idle', format: null,
        sample_rate_hz: null, channels: null, transport_bits: null, physical_bits: 24,
      },
      mixing: null,
      bluetooth: {
        available: true,
        writable: true,
        controller: { available: true, powered: true, discoverable: false, pairable: false, alias: 'HiFi Audio' },
        devices: [fixtureDevice],
        streams: [],
        pairing_expires_at: null,
        confirmation: null,
      },
      health: {
        resources: { scope: 'simulated', cpu_percent: 0, memory_percent: 36.2, disk_percent: null },
        services: [
          { name: 'pipewire', status: 'active', detail: null },
          { name: 'mpd', status: 'inactive', detail: null },
          { name: 'upmpdcli', status: 'unavailable', detail: null },
        ],
      },
    }),
    connected: ref(true),
    operator,
    canControl: computed(() => operator.value),
    selectedSource: computed(() => null),
    selectSource: vi.fn(),
    pending: ref(false),
    loading: ref(false),
    error: ref(''),
    clock: ref(Date.parse(observedAt)),
    receivedAt: ref(Date.parse(observedAt)),
    pair: vi.fn().mockResolvedValue(true),
    device: vi.fn().mockResolvedValue(true),
    player: vi.fn().mockResolvedValue(true),
    master: vi.fn().mockResolvedValue(true),
    setPolicy: vi.fn().mockResolvedValue(true),
    refresh: vi.fn().mockResolvedValue(undefined),
  }
}

describe('Bluetooth management', () => {
  it('starts pairing, shows the countdown, and removes guest actions on expiry', async () => {
    const dashboard = demoDashboard()
    const wrapper = renderDashboard(DevicesView, dashboard)

    element(wrapper, '.pairing-controls button').click()
    expect(dashboard.pair).toHaveBeenCalledWith('start')
    dashboard.state.value.bluetooth.pairing_expires_at = '2026-01-01T00:02:00Z'
    await nextTick()
    expect(element(wrapper, '[role="timer"]').textContent).toBe('2:00')
    expect(wrapper.textContent).toContain('selecciona HiFi Audio')
    element(wrapper, '.pairing-controls button:first-of-type').click()
    expect(dashboard.pair).toHaveBeenLastCalledWith('cancel')
    element(wrapper, '.pairing-controls button:last-of-type').click()
    expect(dashboard.pair).toHaveBeenLastCalledWith('simulate')
    element(wrapper, '.pairing-controls button:nth-child(2)').click()
    expect(dashboard.pair).toHaveBeenLastCalledWith('simulate_request')

    dashboard.clock.value += 120_000
    await nextTick()
    expect(wrapper.querySelector('[role="timer"]')).toBeNull()
    expect(wrapper.textContent).toContain('Emparejamiento cerrado')
  })

  it('requires an explicit confirmation before forgetting a device', async () => {
    const dashboard = demoDashboard()
    const wrapper = renderDashboard(DevicesView, dashboard)
    const dialog = element<HTMLDialogElement>(wrapper, 'dialog')
    const showModal = vi.fn()
    const close = vi.fn()
    Object.assign(dialog, { showModal, close })

    element(wrapper, '.device-button-forget').click()
    await nextTick()
    expect(showModal).toHaveBeenCalledOnce()
    expect(dialog.textContent).toContain('¿Olvidar Teléfono de prueba?')
    expect(dashboard.device).not.toHaveBeenCalled()

    element(dialog, '.device-button-danger').click()
    await vi.waitFor(() => expect(close).toHaveBeenCalledOnce())
    expect(dashboard.device).toHaveBeenCalledWith('guest-1', 'forget')
  })

  it('withholds actions when live Bluetooth is unavailable', () => {
    const dashboard = demoDashboard()
    dashboard.state.value.mode = 'live'
    dashboard.state.value.bluetooth.available = false
    const wrapper = renderDashboard(DevicesView, dashboard)

    expect(wrapper.textContent).toContain('El agente Bluetooth del equipo aún no está conectado')
    expect(wrapper.querySelector('.pairing-controls')).toBeNull()
    expect(wrapper.querySelector('.device-row')).toBeNull()
  })

  it('presents the current confirmation only to the operator and sends a decision tied to its ID', async () => {
    const dashboard = demoDashboard()
    dashboard.state.value.mode = 'live'
    dashboard.state.value.bluetooth.pairing_expires_at = '2026-01-01T00:02:00Z'
    dashboard.state.value.bluetooth.confirmation = {
      id: 'test-confirmation', name: 'Teléfono del invitado', device_id: 'guest-2', passkey: 3289,
    }
    const wrapper = renderDashboard(DevicesView, dashboard)

    expect(element(wrapper, '.passkey').textContent).toBe('003289')
    element(wrapper, '.pairing-confirmation .device-button:first-child').click()
    expect(dashboard.pair).toHaveBeenLastCalledWith('confirm', { confirmation_id: 'test-confirmation', accept: false })
    element(wrapper, '.pairing-confirmation .device-button-primary').click()
    expect(dashboard.pair).toHaveBeenLastCalledWith('confirm', { confirmation_id: 'test-confirmation', accept: true })

    dashboard.operator.value = false
    await nextTick()
    expect(wrapper.querySelector('.pairing-confirmation')).toBeNull()
    expect(element<HTMLButtonElement>(wrapper, '.pairing-controls .device-button').disabled).toBe(true)
  })

  it('disables pairing when the controller is unpowered and prevents writes for stale snapshots', async () => {
    const dashboard = demoDashboard()
    dashboard.state.value.mode = 'live'
    dashboard.state.value.bluetooth.controller!.powered = false
    const wrapper = renderDashboard(DevicesView, dashboard)
    expect(wrapper.textContent).toContain('El controlador Bluetooth está apagado.')
    expect(element<HTMLButtonElement>(wrapper, '.pairing-controls button').disabled).toBe(true)

    dashboard.state.value.bluetooth.controller!.powered = true
    dashboard.state.value.bluetooth.stale = true
    await nextTick()
    expect(wrapper.textContent).toContain('Lectura anterior')
    expect(element<HTMLButtonElement>(wrapper, '.pairing-controls button').disabled).toBe(true)
    expect(element<HTMLButtonElement>(wrapper, '.device-row button').disabled).toBe(true)
  })

  it('distinguishes each device and avoids offering ambiguous gain controls', async () => {
    const dashboard = demoDashboard()
    dashboard.state.value.bluetooth.devices.push(laptop)
    dashboard.state.value.bluetooth.streams = [
      pcm, { ...pcm, id: 'pcm-2', device_id: laptop.id, codec: 'AAC', transport_active: false, audio_flowing: false },
    ]
    const wrapper = renderDashboard(DevicesView, dashboard)

    expect(wrapper.querySelectorAll('.device-row')).toHaveLength(2)
    expect(wrapper.querySelectorAll('.device-stream')).toHaveLength(2)
    expect(wrapper.textContent).toContain('Transporte activo')
    expect(wrapper.textContent).toContain('Transporte en reposo')
    expect(wrapper.textContent).not.toContain('Flujo de audio detectado')
    expect(wrapper.textContent).toContain('PCM 48 kHz · 2 ch · S16_LE')
    element(wrapper, '[aria-label="Silenciar Portátil"]').click()
    expect(dashboard.device).toHaveBeenLastCalledWith('laptop', 'mute', { muted: true })
    const phoneVolume = element<HTMLInputElement>(wrapper, '[aria-label="Volumen Teléfono de prueba"]')
    phoneVolume.value = '32'
    phoneVolume.dispatchEvent(new Event('change'))
    expect(dashboard.device).toHaveBeenLastCalledWith('guest-1', 'volume', { level: 32 })
    element(wrapper, '[aria-label="Retirar confianza Portátil"]').click()
    expect(dashboard.device).toHaveBeenLastCalledWith('laptop', 'untrust')

    dashboard.state.value.bluetooth.streams.push({ ...pcm, id: 'pcm-alternate' })
    await nextTick()
    expect(wrapper.querySelector('[aria-label="Volumen Teléfono de prueba"]')).toBeNull()
    expect(wrapper.querySelector('[aria-label="Silenciar Teléfono de prueba"]')).toBeNull()
    expect(wrapper.querySelector('[aria-label="Volumen Portátil"]')).not.toBeNull()
  })
})

describe('System diagnostics', () => {
  it('renders zero and missing readings distinctly and allows refresh while disconnected', async () => {
    const dashboard = demoDashboard()
    dashboard.connected.value = false
    const wrapper = renderDashboard(SystemView, dashboard)

    expect(element(wrapper, '[role="status"]').textContent).toContain('última lectura disponible')
    expect(element(wrapper, 'meter[aria-label="Procesador"]').getAttribute('value')).toBe('0')
    expect(wrapper.querySelector('meter[aria-label="Disco"]')).toBeNull()
    expect(element(wrapper, '.metric-unknown').textContent).toBe('Sin lectura')
    expect(element(wrapper, '.service-inactive').textContent).toBe('Inactivo')
    expect(element(wrapper, '.service-unavailable').textContent).toBe('Sin lectura')
    element(wrapper, '.refresh-button').click()
    expect(dashboard.refresh).toHaveBeenCalledOnce()
  })

  it('separates host services and active transports from container and policy diagnostics', () => {
    const dashboard = demoDashboard()
    dashboard.state.value.bluetooth.services = [{ name: 'BlueALSA', status: 'active' }]
    dashboard.state.value.bluetooth.devices.push(laptop)
    dashboard.state.value.bluetooth.streams = [
      pcm,
      { ...pcm, id: 'pcm-2', device_id: laptop.id, codec: 'AAC' },
      { ...pcm, id: 'pcm-3', transport_active: false },
    ]
    dashboard.state.value.arbitration = {
      policy: 'bluetooth_mix', available_policies: ['exclusive', 'bluetooth_mix', 'mix_all'],
      status: 'active', managed: true, suppressed: [], detail: null, version: '0.3.0',
    }
    const wrapper = renderDashboard(SystemView, dashboard)
    const host = element(wrapper, '[aria-labelledby="host-services-title"]')

    expect(host.textContent).toContain('BlueALSA')
    expect(host.textContent).not.toContain('pipewire')
    expect(host.querySelectorAll('.transport-list li')).toHaveLength(2)
    expect(host.textContent).toContain('Portátil · AAC')
    expect(element(wrapper, '[aria-labelledby="arbitration-title"]').textContent).toContain('Mezcla Bluetooth')
    expect(element(wrapper, '[aria-labelledby="arbitration-title"]').textContent).toContain('0.3.0')
  })
})
