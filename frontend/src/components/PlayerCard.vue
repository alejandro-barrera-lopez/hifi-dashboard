<script setup lang="ts">
import { AudioLines, Disc3, Expand, Pause, Play, Repeat, Repeat1, Settings2, Shuffle, SkipBack, SkipForward, Volume2, VolumeX, X } from '@lucide/vue'
import { computed, ref, watch } from 'vue'
import { useDashboard } from '../dashboard'
import { formatTime, usePlayback } from '../playback'
import { labels as t, sourceLabels, sourceStatusLabels } from '../strings'
import type { PlayerAction, RepeatMode } from '../types'
import RangeSlider from './RangeSlider.vue'

const { state, player, master, pending, connected, canControl } = useDashboard()
const { source, position } = usePlayback()
const track = computed(() => source.value?.track)
const artFailed = ref(false)
const artworkDialog = ref<HTMLDialogElement | null>(null)
const advancedOpen = ref(false)

watch(() => track.value?.artwork, () => { artFailed.value = false })
const playing = computed(() => source.value?.status === 'playing' && source.value.active)
const duration = computed(() => track.value?.duration_ms ?? null)
const playbackAction = computed(() => playing.value ? 'pause' : 'play')
const volume = computed(() => state.value?.master_volume)
const sourceVolume = computed(() => source.value?.volume ?? null)
const masterDisabled = computed(() => pending.value || !connected.value || !canControl.value || !volume.value?.controllable)

const hasOptions = computed(() => source.value?.shuffle != null || source.value?.repeat != null)
const repeatLabels = { off: t.repeatOff, context: t.repeatContext, track: t.repeatTrack } as const

function can(action: PlayerAction) {
  return connected.value && canControl.value && !pending.value && !!source.value?.capabilities.includes(action)
}

function apply(action: PlayerAction, value?: number | boolean | RepeatMode) {
  if (source.value) void player(source.value.id, action, value)
}

function cycleRepeat() {
  const mode = source.value?.repeat
  apply('repeat', mode === 'off' ? 'context' : mode === 'context' ? 'track' : 'off')
}
</script>

<template>
  <article class="player-panel panel" :aria-label="t.nowPlaying">
    <button type="button" class="artwork" :aria-label="t.showArtwork" @click="artworkDialog?.showModal()">
      <img
        v-if="track?.artwork && !artFailed"
        :src="track.artwork"
        alt=""
        referrerpolicy="no-referrer"
        @error="artFailed = true"
      />
      <Disc3 v-else :size="112" :stroke-width=".8" aria-hidden="true" />
      <span class="artwork-expand"><Expand :size="16" aria-hidden="true" /></span>
    </button>

    <div class="player-body">
      <div class="track-heading">
        <div class="track-meta">
          <div class="playback-state" :class="{ 'is-playing': playing }">
            <AudioLines :size="15" aria-hidden="true" />
            <span>{{ source ? sourceStatusLabels[source.status] : t.inactive }}</span>
          </div>
          <span v-if="source && source.status !== 'unavailable'" class="track-source">
            {{ sourceLabels[source.id].title }}
          </span>
        </div>
        <h2 class="track-title">{{ track ? track.title ?? t.unknownTrack : t.noTrack }}</h2>
        <p v-if="track" class="track-credit">
          <span v-if="track.artists.length">{{ track.artists.join(', ') }}</span>
          <span v-if="track.artists.length && track.album" class="track-divider" aria-hidden="true">·</span>
          <span v-if="track.album">{{ track.album }}</span>
        </p>
        <p v-else class="track-credit">{{ state?.mode === 'demo' ? t.noTrackDetails : t.noTrackLive }}</p>
      </div>

      <div class="track-controls">
        <div class="timeline">
          <RangeSlider
            :label="t.seek"
            :value="position ?? 0"
            :maximum="duration ?? 1"
            :value-text="formatTime(position)"
            :disabled="!can('seek') || !duration"
            @commit="apply('seek', $event)"
          />
          <div class="time-labels"><span>{{ formatTime(position) }}</span><span>{{ formatTime(duration) }}</span></div>
        </div>
        <div class="playback-buttons">
          <button type="button" class="icon-button" :aria-label="t.previous" :title="t.previous" :disabled="!can('previous')" @click="apply('previous')">
            <SkipBack :size="21" fill="currentColor" aria-hidden="true" />
          </button>
          <button type="button" class="main-play icon-button" :aria-label="playing ? t.pause : t.play" :title="playing ? t.pause : t.play" :disabled="!can(playbackAction)" @click="apply(playbackAction)">
            <Pause v-if="playing" :size="24" fill="currentColor" aria-hidden="true" />
            <Play v-else :size="24" fill="currentColor" aria-hidden="true" />
          </button>
          <button type="button" class="icon-button" :aria-label="t.next" :title="t.next" :disabled="!can('next')" @click="apply('next')">
            <SkipForward :size="21" fill="currentColor" aria-hidden="true" />
          </button>
        </div>
      </div>

      <div class="volume-bar">
        <div class="volume-group">
          <button type="button" class="icon-button mute-button" :aria-label="volume?.muted ? t.unmute : t.mute" :title="volume?.muted ? t.unmute : t.mute" :disabled="masterDisabled || volume?.muted == null" @click="master({ muted: !volume?.muted })">
            <VolumeX v-if="volume?.muted" :size="19" aria-hidden="true" />
            <Volume2 v-else :size="19" aria-hidden="true" />
          </button>
          <label class="volume-label">
            <span>{{ t.volume }}</span>
            <RangeSlider :label="t.volume" :value="volume?.level ?? 0" :maximum="100" :value-text="volume?.level == null ? t.unknown : volume.level + '%'" :disabled="masterDisabled || volume?.level == null" @commit="master({ level: $event })" />
          </label>
          <span class="volume-number">{{ volume?.level == null ? '—' : `${volume.level}%` }}</span>
        </div>
        <button v-if="sourceVolume !== null || hasOptions" type="button" class="icon-button advanced-button"
          :aria-label="t.advancedControls" :aria-expanded="advancedOpen" aria-controls="source-controls" @click="advancedOpen = !advancedOpen">
          <Settings2 :size="20" aria-hidden="true" />
        </button>
        <div v-if="sourceVolume !== null || hasOptions" id="source-controls" class="source-controls"
          :class="{ 'is-expanded': advancedOpen }">
          <div v-if="sourceVolume !== null" class="volume-group source-volume">
            <label class="volume-label">
              <span>{{ t.sourceVolume }}</span>
              <RangeSlider :label="t.sourceVolume" :value="sourceVolume" :maximum="100" :value-text="sourceVolume + '%'" :disabled="!can('volume')" @commit="apply('volume', $event)" />
            </label>
            <span class="volume-number">{{ sourceVolume }}%</span>
          </div>
          <div v-if="hasOptions" class="playback-options">
            <button v-if="source?.shuffle != null" class="icon-button" type="button" :aria-label="t.shuffle"
              :title="t.shuffle" :aria-pressed="source.shuffle" :disabled="!can('shuffle')" @click="apply('shuffle', !source.shuffle)">
              <Shuffle :size="20" aria-hidden="true" />
            </button>
            <button v-if="source?.repeat != null" class="icon-button" type="button"
              :aria-label="repeatLabels[source.repeat]" :title="repeatLabels[source.repeat]"
              :aria-pressed="source.repeat !== 'off'" :disabled="!can('repeat')" @click="cycleRepeat">
              <Repeat1 v-if="source.repeat === 'track'" :size="20" aria-hidden="true" />
              <Repeat v-else :size="20" aria-hidden="true" />
            </button>
          </div>
        </div>
      </div>
    </div>
  </article>
  <dialog ref="artworkDialog" class="panel artwork-dialog" aria-labelledby="artwork-dialog-title">
    <button type="button" class="icon-button" autofocus :aria-label="t.close" @click="artworkDialog?.close()"><X :size="21" aria-hidden="true" /></button>
    <img v-if="track?.artwork && !artFailed" :src="track.artwork" alt="" referrerpolicy="no-referrer" />
    <h2 id="artwork-dialog-title">{{ track?.title || t.noTrack }}</h2>
    <p v-if="track">{{ [...track.artists, track.album].filter(Boolean).join(' · ') }}</p>
  </dialog>
</template>

<style scoped>
.player-panel {
  background: radial-gradient(ellipse at 9% 9%, #222b38 0%, transparent 58%), var(--surface);
  display: grid;
  grid-template-columns: minmax(0, 0.94fr) minmax(0, 1.65fr);
  gap: clamp(24px, 4vw, 58px);
  padding: clamp(18px, 2.8vw, 37px);
  align-items: center;
}
.artwork {
  padding: 0;
  border: 0;
  position: relative;
  width: 100%;
  aspect-ratio: 1;
  max-width: 325px;
  overflow: hidden;
  border-radius: 12px;
  background: radial-gradient(ellipse at 37% 23%, #465541, #222b29 70%);
  color: #b6c3a6;
  display: grid;
  place-content: center;
  box-shadow: 0 15px 40px #0006;
}
.artwork img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
.artwork-expand { position: absolute; inset: auto 7px 7px auto; display: grid; place-items: center; width: 26px; height: 26px; border-radius: 6px; background: #111a; color: #fff; }
.artwork-dialog { color: var(--text); width: min(460px, calc(100vw - 24px)); max-height: 95dvh; padding: 14px; }
.artwork-dialog::backdrop { background: #080a08db; }
.artwork-dialog button { display: grid; margin: 0 0 4px auto; }
.artwork-dialog img { display: block; width: 100%; max-height: min(52dvh, 410px); object-fit: contain; }
.artwork-dialog h2, .artwork-dialog p { margin: 9px 0 2px; overflow-wrap: anywhere; }
.artwork-dialog p { color: var(--muted); }
.player-body { min-width: 0; align-self: stretch; display: flex; flex-direction: column; justify-content: center; }
.track-meta { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }
.playback-state { display: flex; align-items: center; gap: 7px; color: var(--muted); font-size: .79rem; font-weight: 750; }
.playback-state.is-playing { color: var(--accent); }
.track-source { padding: 3px 9px; border: 1px solid #fff2; border-radius: 5px; font-size: .73rem; color: #c9cbbf; }
.track-title { font-size: clamp(2.2rem, 5vw, 4.65rem); line-height: 1.04; letter-spacing: -.075em; font-weight: 800; margin: 0; overflow-wrap: anywhere; }
.track-credit { min-height: 1.55em; margin: 10px 0 22px; color: #bfc1b6; overflow-wrap: anywhere; }
.track-divider { margin-inline: 8px; color: #818477; }
.timeline .range { display: block; }
.time-labels { display: flex; justify-content: space-between; color: var(--muted); font-size: .75rem; font-variant-numeric: tabular-nums; margin-top: 1px; }
.playback-buttons { display: flex; justify-content: center; align-items: center; gap: clamp(11px, 2vw, 24px); margin: 3px 0 19px; }
.main-play { width: 57px; height: 57px; border-radius: 50%; background: var(--accent); color: #161a0e; }
.main-play:hover:not(:disabled) { background: #d3f792; }
.main-play:disabled { background: #5a5d50; color: #25271f; }
.volume-bar { border-top: 1px solid var(--border); padding-top: 12px; display: flex; gap: 14px; align-items: center; }
.volume-group { display: flex; gap: 10px; align-items: center; flex: 1; min-width: 0; }
.volume-label { flex: 1; font-size: .73rem; font-weight: 700; color: var(--muted); line-height: 1.15; min-width: 0; }
.volume-label .range { display: block; min-height: 25px; }
.volume-number { font-size: .75rem; min-width: 3ch; text-align: right; font-variant-numeric: tabular-nums; color: #c9cbbf; }
.mute-button { margin-left: -6px; }
.source-volume { border-left: 1px solid var(--border); padding-left: 14px; }
.source-controls { flex: 1; min-width: 0; display: flex; align-items: center; gap: 5px; }
.playback-options { display: flex; }
.playback-options button[aria-pressed="true"] { color: var(--accent); background: #29341e; }
.advanced-button { display: none; }
@media (min-width: 741px) and (max-width: 1180px) {
  .volume-bar { align-items: flex-start; }
  .source-controls { flex-wrap: wrap; }
  .playback-options { justify-content: flex-end; flex-basis: 100%; }
}
@media (max-width: 1000px) {
  .player-panel { grid-template-columns: minmax(0, .9fr) minmax(0, 1.32fr); gap: 24px; }
}
@media (max-width: 740px), (max-width: 950px) and (max-height: 500px) and (orientation: landscape) {
  .player-panel { grid-template-columns: 84px minmax(0, 1fr); gap: 7px 13px; padding: 14px; border-radius: 15px; align-items: center; }
  .artwork { width: 84px; border-radius: 9px; }
  .artwork > svg { width: 44px; height: 44px; }
  .artwork-expand { width: 23px; height: 23px; inset: auto 4px 4px auto; }
  .artwork-expand svg { width: 13px; }
  .player-body { display: contents; }
  .track-meta { margin-bottom: 4px; gap: 5px 8px; }
  .track-source { padding: 1px 5px; font-size: .64rem; }
  .playback-state { font-size: .69rem; }
  .track-title { font-size: clamp(1.34rem, 5.2vw, 2rem); letter-spacing: -.05em; }
  .track-title, .track-credit { overflow: hidden; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow-wrap: anywhere; }
  .track-credit { min-height: 0; margin: 4px 0 0; font-size: .76rem; }
  .track-divider { margin-inline: 4px; }
  .track-controls, .volume-bar { grid-column: 1 / -1; min-width: 0; }
  .time-labels { margin-top: -6px; }
  .timeline .range, .volume-label .range { min-height: 44px; }
  .playback-buttons { margin: 2px 0 0; gap: 20px; }
  .main-play { width: 52px; height: 52px; }
  .volume-bar { gap: 5px; padding-top: 4px; flex-wrap: wrap; }
  .volume-group { gap: 6px; }
  .volume-label { display: flex; flex-direction: column; justify-content: center; }
  .volume-label > span { margin-top: 8px; margin-bottom: -11px; }
  .volume-number { color: var(--text); }
  .source-controls { display: none; flex: 1 0 100%; }
  .source-controls.is-expanded { display: flex; padding-top: 5px; border-top: 1px solid var(--border); }
  .source-volume { padding-left: 0; border-left: 0; }
  .advanced-button { display: inline-grid; margin-right: -6px; }
}
@media (max-width: 950px) and (max-height: 500px) and (orientation: landscape) {
  .player-panel { grid-template-columns: 76px minmax(110px, .75fr) minmax(0, 1.25fr); gap: 4px 12px; }
  .artwork { width: 76px; }
  .track-controls { grid-column: 3; grid-row: 1; }
  .volume-bar { grid-column: 1 / -1; }
}
</style>
