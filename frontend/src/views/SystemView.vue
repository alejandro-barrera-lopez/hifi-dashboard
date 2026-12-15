<script setup lang="ts">
import { Activity, Bluetooth, Cpu, Database, MemoryStick, RefreshCw, Server } from '@lucide/vue'
import { computed, ref } from 'vue'
import { useDashboard } from '../dashboard'
import { arbitrationLabels, policyLabels } from '../strings'
import { systemText as text } from './detailStrings'

const { state, connected, refresh } = useDashboard()
const refreshing = ref(false)
const bluetooth = computed(() => state.value?.bluetooth)
const bluetoothAvailable = computed(() => bluetooth.value?.available && !bluetooth.value?.stale)
const serviceGroups = computed(() => [
  { key: 'player', title: text.services, readings: state.value?.health.services ?? [], empty: text.noServices },
  { key: 'host', title: text.host, readings: bluetoothAvailable.value ? bluetooth.value?.services ?? [] : [], empty: text.noHostServices },
] as const)
const controller = computed(() => bluetooth.value?.controller)
const controllerStatus = computed(() => {
  const radio = controller.value
  if (!bluetoothAvailable.value || !radio?.available || radio.powered == null) return text.unknown
  return radio.powered ? radio.alias || text.serviceStatus.active : text.controllerOff
})
const activeTransports = computed(() => {
  if (!bluetoothAvailable.value) return []
  const devices = new Map(bluetooth.value?.devices.map(item => [item.id, item.name]))
  return (bluetooth.value?.streams ?? []).filter(stream => stream.transport_active).map(stream => ({
    id: stream.id,
    name: devices.get(stream.device_id) ?? text.anonymousDevice,
    codec: stream.codec,
  }))
})
const arbitration = computed(() => state.value?.arbitration)
const resourceValues = computed(() => state.value?.health.resources)
const metrics = computed(() => [
  { name: text.cpu, icon: Cpu, value: resourceValues.value?.cpu_percent },
  { name: text.memory, icon: MemoryStick, value: resourceValues.value?.memory_percent },
  { name: text.disk, icon: Database, value: resourceValues.value?.disk_percent },
])

const readingTime = computed(() => {
  const timestamp = state.value?.observed_at
  if (!timestamp || Number.isNaN(Date.parse(timestamp))) return null
  return new Intl.DateTimeFormat('es-ES', { dateStyle: 'medium', timeStyle: 'medium' }).format(new Date(timestamp))
})
const percentFormat = new Intl.NumberFormat('es-ES', { style: 'percent', maximumFractionDigits: 1 })

async function updateReadings() {
  refreshing.value = true
  try {
    await refresh()
  } finally {
    refreshing.value = false
  }
}
</script>

<template>
  <div class="system-view">
    <header class="page-heading system-heading">
      <div>
        <h1>{{ text.title }}</h1>
        <p>{{ text.description }}</p>
      </div>
      <button type="button" class="action-button refresh-button" :disabled="refreshing" @click="updateReadings">
        <RefreshCw :size="16" aria-hidden="true" />{{ text.refresh }}
      </button>
    </header>

    <p v-if="!connected" class="panel diagnostics-offline" role="status">{{ text.disconnected }}</p>

    <section class="resources-section" aria-labelledby="resource-title">
      <div class="section-heading">
        <h2 id="resource-title">{{ resourceValues?.scope === 'container' || state?.mode === 'demo' ? text.resources : text.filesystem }}</h2>
        <span v-if="state?.mode === 'demo'" class="simulation-label">{{ text.simulated }}</span>
      </div>
      <div class="metric-grid">
        <article v-for="metric in metrics" :key="metric.name" class="panel metric">
          <div class="metric-heading">
            <span class="metric-icon" aria-hidden="true"><component :is="metric.icon" :size="19" /></span>
            <h3>{{ metric.name }}</h3>
          </div>
          <template v-if="metric.value != null">
            <div class="metric-value">{{ percentFormat.format(metric.value / 100) }}</div>
            <meter min="0" max="100" :value="metric.value" :aria-label="metric.name" />
          </template>
          <span v-else class="metric-unknown">{{ text.unknown }}</span>
        </article>
      </div>
    </section>

    <section v-for="group in serviceGroups" :key="group.key" class="services-section" :aria-labelledby="`${group.key}-services-title`">
      <div class="section-heading">
        <h2 :id="`${group.key}-services-title`">{{ group.title }}</h2>
        <p v-if="readingTime && group.key === 'player'" class="reading-time">
          {{ text.refreshed }} · <time :datetime="state?.observed_at">{{ readingTime }}</time>
        </p>
      </div>
      <div v-if="group.key === 'host'" class="panel host-summary">
        <div class="host-overview">
          <span class="service-icon" aria-hidden="true"><Bluetooth :size="19" /></span>
          <div class="service-info">
            <h3>{{ text.agent }}</h3>
            <p v-if="state?.mode === 'demo'">{{ text.simulated }}</p>
            <p v-else-if="!bluetoothAvailable">{{ text.agentOffline }}</p>
            <p v-else-if="!bluetooth?.writable">{{ text.readOnly }}</p>
          </div>
          <span class="service-status" :class="{ 'service-active': bluetoothAvailable }">
            <span aria-hidden="true" />{{ bluetoothAvailable ? text.serviceStatus.active : text.serviceStatus.unavailable }}
          </span>
        </div>
        <dl class="diagnostic-list">
          <div>
            <dt>{{ text.controller }}</dt>
            <dd>{{ controllerStatus }}</dd>
          </div>
          <div>
            <dt>{{ text.activeTransports }}</dt>
            <dd>{{ bluetoothAvailable ? activeTransports.length : text.unknown }}</dd>
          </div>
        </dl>
        <ul v-if="activeTransports.length" class="transport-list">
          <li v-for="stream in activeTransports" :key="stream.id">{{ stream.name }}<span v-if="stream.codec"> · {{ stream.codec }}</span></li>
        </ul>
      </div>
      <ul v-if="group.readings.length" class="panel services-list">
        <li v-for="service in group.readings" :key="service.name" class="service-row">
          <span class="service-icon" aria-hidden="true"><component :is="service.status === 'active' ? Activity : Server" :size="18" /></span>
          <div class="service-info">
            <h3>{{ service.name }}</h3>
            <p v-if="service.status !== 'active'">{{ text.serviceDetail[service.status] }}</p>
          </div>
          <span class="service-status" :class="`service-${service.status}`">
            <span aria-hidden="true" />{{ text.serviceStatus[service.status] }}
          </span>
        </li>
      </ul>
      <p v-else class="panel empty-services">{{ group.empty }}</p>
    </section>

    <section v-if="arbitration" class="services-section" aria-labelledby="arbitration-title">
      <h2 id="arbitration-title">{{ text.arbitration }}</h2>
      <div class="panel host-summary arbitration-summary">
        <strong>{{ policyLabels[arbitration.policy].title }}</strong>
        <span>{{ arbitrationLabels[arbitration.status] }}</span>
        <span v-if="arbitration.version" class="reading-time">{{ text.arbiterVersion }} {{ arbitration.version }}</span>
      </div>
    </section>
  </div>
</template>

<style scoped>
.system-view { display: grid; gap: 24px; }
.system-heading { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 12px 20px; }
.refresh-button { display: inline-flex; align-items: center; justify-content: center; gap: 8px; min-height: 44px; }
.diagnostics-offline { margin: 0; padding: 14px 18px; color: #f3cb84; }
.resources-section, .services-section { display: grid; gap: 12px; }
.section-heading { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px 12px; }
.system-view h2, .system-view h3 { margin: 0; }
.system-view h2 { font-size: 1.15rem; letter-spacing: -.025em; }
.simulation-label, .reading-time { color: var(--muted); font-size: .79rem; }
.reading-time { margin: 0; }
.metric-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.metric { padding: clamp(14px, 2.4vw, 23px); min-width: 0; }
.metric-heading { display: flex; align-items: center; gap: 8px; }
.metric-heading h3 { color: var(--muted); font-size: .9rem; font-weight: 600; }

.metric-icon, .service-icon {
  display: grid;
  flex: 0 0 auto;
  place-items: center;
  width: 36px;
  height: 36px;
  border-radius: 10px;
  color: var(--accent);
  background: #2a3221;
}

.metric-value { margin: 14px 0 9px; font-size: clamp(1.45rem, 3vw, 2rem); font-variant-numeric: tabular-nums; font-weight: 700; }
.metric-unknown { display: block; margin-top: 16px; color: var(--muted); }
meter { display: block; appearance: none; width: 100%; height: 5px; }
meter::-webkit-meter-bar { border: 0; height: 5px; border-radius: 999px; background: var(--border); }
meter::-webkit-meter-optimum-value { border-radius: 999px; background: var(--accent); }
meter::-moz-meter-bar { border-radius: 999px; background: var(--accent); }
.services-list { list-style: none; margin: 0; padding: 0 clamp(14px, 2.4vw, 23px); }

.service-row {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 12px;
  padding: 14px 0;
}

.service-row + .service-row { border-top: 1px solid var(--border); }
.service-icon { color: var(--muted); background: var(--surface-hover); }
.service-info { overflow-wrap: anywhere; }
.service-info h3 { font-size: .96rem; font-weight: 650; }
.service-info p { margin: 3px 0 0; color: var(--muted); line-height: 1.45; font-size: .81rem; }

.service-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--muted);
  font-size: .8rem;
  white-space: nowrap;
}

.service-status span { width: 7px; height: 7px; background: currentColor; border-radius: 50%; }
.service-active { color: var(--accent); }
.service-inactive { color: #f3cb84; }
.empty-services { margin: 0; padding: 20px; color: var(--muted); }
.host-summary { display: grid; gap: 12px; padding: clamp(14px, 2.4vw, 23px); min-width: 0; }
.host-overview { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: 12px; }
.diagnostic-list { display: grid; gap: 7px; margin: 0; font-size: .85rem; }
.diagnostic-list div { display: flex; justify-content: space-between; gap: 12px; }
.diagnostic-list dt { color: var(--muted); }
.diagnostic-list dd { margin: 0; text-align: right; overflow-wrap: anywhere; min-width: 0; }
.transport-list { display: grid; gap: 6px; list-style: none; margin: 0; padding: 0; font-size: .8rem; }
.transport-list li { padding: 8px 11px; border-radius: 8px; background: var(--surface-hover); overflow-wrap: anywhere; }
.transport-list span, .arbitration-summary span { color: var(--muted); }

@media (max-width: 480px) {
  .metric-grid { grid-template-columns: 1fr; }
  .metric {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    gap: 12px;
  }
  .metric-value, .metric-unknown { margin: 0; }
  .metric meter { grid-column: 1 / -1; }
  .service-row { gap: 8px; }
}
</style>
