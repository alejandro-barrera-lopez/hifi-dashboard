<script setup lang="ts">
import { Activity, Bluetooth, CircleAlert, CornerUpRight } from '@lucide/vue'
import { computed } from 'vue'
import MixerPanel from '../components/MixerPanel.vue'
import PlayerCard from '../components/PlayerCard.vue'
import SignalPath from '../components/SignalPath.vue'
import { sourceIcons } from '../components/sourceIcons'
import { useDashboard } from '../dashboard'
import { labels as t, sourceLabels, sourceStatusLabels } from '../strings'

const { state, selectSource, selectedSource, pending, connected } = useDashboard()
const sources = computed(() => state.value?.sources.filter(source => source.id !== 'youtube') ?? [])
const bluetoothTransportActive = computed(() => !!state.value?.bluetooth.available && !state.value.bluetooth.stale
  && state.value.bluetooth.streams?.some(stream => stream.transport_active))

function sourceStatus(id: string, status: keyof typeof sourceStatusLabels) {
  return id === 'bluetooth' && status !== 'playing' && bluetoothTransportActive.value
    ? t.transportActive : sourceStatusLabels[status]
}
</script>

<template>
  <div class="home">
    <div class="page-heading">
      <h1 id="page-title" tabindex="-1">{{ t.nowPlaying }}</h1>
    </div>
    <PlayerCard />

    <div class="home-tools">
      <section class="sources" aria-labelledby="sources-title">
        <h2 id="sources-title">{{ t.sources }}</h2>
        <div class="source-grid">
          <button
            v-for="source in sources"
            :key="source.id"
            type="button"
            class="source-card panel"
            :class="['source-' + source.id, { 'is-selected': selectedSource === source.id, 'is-playing': source.status === 'playing' && source.active }]"
            :aria-label="`${sourceLabels[source.id].title}, ${sourceStatus(source.id, source.status)}`"
            :aria-pressed="selectedSource === source.id"
            :disabled="!connected || pending || (state?.mode === 'live' ? source.status === 'unavailable' : !source.capabilities.includes('select'))"
            @click="selectSource(source.id)"
          >
            <span class="source-icon"><component :is="sourceIcons[source.id]" :size="21" aria-hidden="true" /></span>
            <span class="source-data">
              <strong><span class="source-full">{{ sourceLabels[source.id].title }}</span><span class="source-compact">{{ source.id === 'spotify' ? t.spotifyShort : sourceLabels[source.id].title }}</span></strong>
              <small>{{ sourceLabels[source.id].subtitle }}</small>
              <span class="source-status">{{ sourceStatus(source.id, source.status) }}</span>
            </span>
            <Activity v-if="source.status === 'playing' && source.active" :size="16" class="source-action" aria-hidden="true" />
            <CornerUpRight v-else-if="source.capabilities.includes('select')" :size="16" class="source-action" aria-hidden="true" />
          </button>
        </div>
      </section>
      <div v-if="state?.overlapping_sources.length" class="notice overlap" role="status">
        <CircleAlert :size="17" aria-hidden="true" />
        <span>{{ t.overlap }} {{ state.overlapping_sources.map(id => sourceLabels[id].title).join(' · ') }}.</span>
      </div>
      <MixerPanel />
      <SignalPath />
      <a v-if="state?.bluetooth.available" class="guest-shortcut action-button" href="#/dispositivos">
        <Bluetooth :size="17" aria-hidden="true" />{{ t.guestShortcut }}
      </a>
    </div>
  </div>
</template>

<style scoped>
.home { display: flex; flex-direction: column; gap: clamp(18px, 2.3vw, 28px); }
.home-tools { display: contents; }
.home .page-heading { margin: 0 0 -7px; }
.sources h2 { margin: 0 0 11px; font-size: 1.22rem; letter-spacing: -.025em; }
.source-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 13px; }
.source-card { text-align: left; min-width: 0; display: flex; align-items: flex-start; gap: 11px; padding: 15px; color: var(--text); background: var(--surface); }
.source-card:disabled { cursor: default; }
.source-card:hover:not(:disabled) { background: var(--surface-hover); border-color: #676d5c; }
.source-card.is-selected { border-color: #82915a; background: linear-gradient(125deg, #262e1b 0%, var(--surface) 72%); }
.source-icon { width: 38px; height: 38px; display: grid; place-items: center; border-radius: 9px; flex: none; }
.source-spotify .source-icon { background: #293d23; color: #b6e693; }
.source-navidrome .source-icon { background: #373121; color: #f0c77a; }
.source-bluetooth .source-icon { background: #243444; color: #9ac9ff; }
.source-data { display: grid; flex: 1; min-width: 0; overflow-wrap: anywhere; }
.source-data strong { font-size: .92rem; }
.source-data small { color: var(--muted); font-size: .73rem; margin-top: 1px; }
.source-status { color: #b9bbae; font-size: .73rem; font-weight: 700; margin-top: 6px; }
.source-status::before { content: ''; display: inline-block; vertical-align: 1px; width: 6px; height: 6px; margin-right: 6px; border-radius: 50%; background: #7c8172; }
.is-playing .source-status, .is-playing .source-action { color: var(--accent); }
.is-playing .source-status::before { background: var(--accent); }
.source-action { color: var(--muted); flex: none; margin: 2px 0 0 auto; }
.source-compact { display: none; }
.overlap { color: #f1cf8f; }
.guest-shortcut { align-self: flex-start; min-height: 44px; }
@media (max-width: 900px) { .source-action { display: none; } }
@media (max-width: 740px), (max-width: 950px) and (max-height: 500px) and (orientation: landscape) {
  .home { gap: 13px; }
  .home .page-heading, .sources h2 { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .source-grid { gap: 7px; }
  .source-card { flex-direction: column; align-items: center; text-align: center; justify-content: center; gap: 4px; padding: 8px 3px; border-radius: 12px; min-height: 64px; }
  .source-icon { width: 28px; height: 28px; border-radius: 7px; }
  .source-icon svg { width: 16px; height: 16px; }
  .source-data { display: block; flex: none; overflow-wrap: normal; }
  .source-compact { display: inline; }
  .source-full, .source-data small, .source-action { display: none; }
  .source-data strong { font-size: .73rem; }
  .source-status { font-size: .62rem; display: block; margin-top: 2px; }
  .overlap { font-size: .74rem; }
}
@media (max-width: 950px) and (max-height: 500px) and (orientation: landscape) {
  .home { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr); align-items: start; gap: 8px 11px; }
  .home-tools { display: grid; min-width: 0; gap: 8px; }
}
</style>
