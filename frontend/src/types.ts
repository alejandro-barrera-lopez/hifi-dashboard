export type SourceId = 'spotify' | 'navidrome' | 'bluetooth' | 'youtube'
export type PlayerAction = 'play' | 'pause' | 'previous' | 'next' | 'seek' | 'volume' | 'mute' | 'select' | 'shuffle' | 'repeat'
export type RepeatMode = 'off' | 'context' | 'track'
export type SourceStatus = 'unavailable' | 'idle' | 'playing' | 'paused'
export type PairingAction = 'start' | 'cancel' | 'confirm' | 'simulate' | 'simulate_request'
export type DeviceAction = 'connect' | 'disconnect' | 'trust' | 'untrust' | 'forget' | 'pause' | 'volume' | 'mute'
  | 'simulate_play' | 'simulate_stop'
export type PlaybackPolicy = 'exclusive' | 'bluetooth_mix' | 'mix_all'

export interface Track {
  title: string | null
  artists: string[]
  album: string | null
  artwork: string | null
  duration_ms: number | null
}

export interface Source {
  id: SourceId
  status: SourceStatus
  active: boolean
  track: Track | null
  position_ms: number | null
  volume: number | null
  muted?: boolean | null
  capabilities: PlayerAction[]
  shuffle?: boolean | null
  repeat?: RepeatMode | null
  audio: {
    codec: string | null
    sample_rate_hz: number | null
    bit_depth: number | null
    channels: number | null
    bitrate_kbps: number | null
  }
}

export interface Service {
  name: string
  status: 'active' | 'inactive' | 'unavailable'
  detail?: string | null
}

export interface BluetoothDevice {
  id: string
  name: string
  connected: boolean
  trusted: boolean
  paired: boolean
  can_pause?: boolean
}

export interface BluetoothStream {
  id: string
  device_id: string
  transport_active: boolean
  audio_flowing: boolean | null
  codec: string | null
  sample_rate_hz: number | null
  channels: number | null
  format: string | null
  delay_ms: number | null
  level: number | null
  muted: boolean | null
  volume_controllable: boolean
  mute_controllable: boolean
  suppressed?: boolean
}

export interface BluetoothController {
  available: boolean
  powered: boolean | null
  discoverable: boolean | null
  pairable: boolean | null
  alias?: string | null
}

export interface BluetoothConfirmation {
  id: string
  device_id: string
  name: string
  passkey?: number | null
}

export interface BluetoothState {
  available: boolean
  writable?: boolean
  stale?: boolean
  controller?: BluetoothController | null
  devices: BluetoothDevice[]
  streams?: BluetoothStream[]
  services?: Service[]
  pairing_expires_at: string | null
  confirmation?: BluetoothConfirmation | null
}

export interface ArbitrationState {
  policy: PlaybackPolicy
  available_policies: PlaybackPolicy[]
  managed: boolean
  status: 'disabled' | 'standby' | 'active' | 'degraded'
  suppressed: string[]
  detail: string | null
  version?: string | null
}

export interface Snapshot {
  mode: 'demo' | 'live'
  device_name: string
  device_id: string
  version?: string
  build_commit?: string | null
  observed_at: string
  active_source: SourceId | null
  selected_source: SourceId | null
  overlapping_sources: SourceId[]
  sources: Source[]
  master_volume: {
    level: number | null
    muted: boolean | null
    controllable: boolean
  }
  dac: {
    name: string
    status: 'running' | 'idle' | 'unavailable'
    format: string | null
    sample_rate_hz: number | null
    channels: number | null
    transport_bits: number | null
    physical_bits: number | null
  }
  mixing: boolean | null
  health: {
    services: Service[]
    resources: {
      scope: 'container' | 'filesystem' | 'unavailable' | 'simulated'
      cpu_percent: number | null
      memory_percent: number | null
      disk_percent: number | null
    }
  }
  bluetooth: BluetoothState
  arbitration?: ArbitrationState
}
