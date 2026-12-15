<script setup lang="ts">
import { Bluetooth, Cast, Check, FlaskConical, LockKeyhole, RadioReceiver, SlidersHorizontal } from '@lucide/vue'
import { computed } from 'vue'
import { useDashboard } from '../dashboard'
import { arbitrationDetails, arbitrationLabels, labels as t, policyLabels, sourceLabels, sourceStatusLabels } from '../strings'
import type { PlaybackPolicy } from '../types'

const { state, canControl, connected, pending, setPolicy } = useDashboard()
const arbitration = computed(() => state.value?.arbitration)
const policyDetail = computed(() => {
  const code = arbitration.value?.detail
  return code && Object.hasOwn(arbitrationDetails, code) ? arbitrationDetails[code] : null
})
const bluetooth = computed(() => state.value?.bluetooth)

function policyEnabled(policy: PlaybackPolicy) {
  return canControl.value && connected.value && !pending.value && arbitration.value?.available_policies.includes(policy)
}
</script>

<template>
  <div class="settings">
    <div class="page-heading">
      <h1 id="page-title" tabindex="-1">{{ t.nav.ajustes }}</h1>
      <p>{{ t.settingsIntro }}</p>
    </div>

    <section class="settings-panel panel">
      <span class="settings-icon"><RadioReceiver :size="21" aria-hidden="true" /></span>
      <div>
        <h2>{{ t.settingsDevice }}</h2>
        <dl>
          <div><dt>{{ t.settingsDevice }}</dt><dd>{{ state?.device_name }}</dd></div>
          <div><dt>{{ t.settingsDeviceId }}</dt><dd>{{ state?.device_id }}</dd></div>
          <div><dt>{{ t.version }}</dt><dd>{{ state?.version ?? t.unknown }}</dd></div>
          <div><dt>{{ t.buildCommit }}</dt><dd><code>{{ state?.build_commit ?? t.unknown }}</code></dd></div>
        </dl>
      </div>
    </section>

    <section class="settings-panel panel">
      <span class="settings-icon">
        <FlaskConical v-if="state?.mode === 'demo'" :size="21" aria-hidden="true" />
        <LockKeyhole v-else :size="21" aria-hidden="true" />
      </span>
      <div>
        <h2>{{ t.settingsMode }}</h2>
        <span class="status-pill">{{ state?.mode === 'demo' ? t.demo : canControl ? t.operator : t.live }}</span>
        <p>{{ state?.mode === 'demo' ? t.demoDescription : canControl ? t.operatorDescription : t.liveDescription }}</p>
        <p>{{ t.modeConfig }}</p>
      </div>
    </section>

    <section class="settings-panel panel">
      <span class="settings-icon"><SlidersHorizontal :size="21" aria-hidden="true" /></span>
      <div>
        <h2 id="playback-policy-title">{{ t.playbackPolicy }}</h2>
        <span v-if="arbitration" class="status-pill">{{ arbitrationLabels[arbitration.status] }}</span>
        <p v-else>{{ t.policyPending }}</p>
        <p v-if="policyDetail">{{ policyDetail }}</p>
        <div class="policy-options" role="group" aria-labelledby="playback-policy-title">
          <button v-for="(copy, policy) in policyLabels" :key="policy" type="button" class="policy-option"
            :aria-pressed="arbitration?.policy === policy"
            :disabled="!policyEnabled(policy)" @click="setPolicy(policy)">
            <span>
              <strong>{{ copy.title }}</strong>
              <small>{{ copy.description }}</small>
              <small v-if="arbitration && !arbitration.available_policies.includes(policy)" class="policy-unavailable">{{ t.policyUnavailable }}</small>
            </span>
            <Check v-if="arbitration?.policy === policy" :size="18" aria-hidden="true" />
          </button>
        </div>
        <p v-if="arbitration && arbitration.available_policies.length < 3">{{ t.policyBlocked }}</p>
      </div>
    </section>

    <section class="settings-panel panel">
      <span class="settings-icon"><Bluetooth :size="21" aria-hidden="true" /></span>
      <div>
        <h2>{{ t.hostAgent }}</h2>
        <span class="status-pill">{{ state?.mode === 'demo' ? t.simulated : bluetooth?.available && !bluetooth.stale ? t.connected : t.offline }}</span>
        <p v-if="state?.mode === 'live' && bluetooth?.available && !bluetooth.controller?.available">{{ t.controllerUnavailable }}</p>
        <p v-if="state?.mode === 'live' && bluetooth?.available && !bluetooth.writable">{{ t.hostReadOnly }}</p>
      </div>
    </section>

    <section class="settings-panel panel">
      <span class="settings-icon"><Cast :size="21" aria-hidden="true" /></span>
      <div>
        <h2>{{ sourceLabels.youtube.title }}</h2>
        <p>{{ sourceLabels.youtube.subtitle }} · {{ sourceStatusLabels.unavailable }}</p>
      </div>
    </section>
  </div>
</template>

<style scoped>
.settings { display: grid; gap: 14px; }
.settings .page-heading { margin-bottom: 5px; }
.settings-panel { display: grid; grid-template-columns: auto 1fr; align-items: start; gap: 16px; padding: 21px; }
.settings-panel h2 { font-size: 1.05rem; margin: 0 0 10px; }
.settings-panel p { margin: 8px 0 0; color: var(--muted); line-height: 1.6; }
.settings-icon { display: grid; place-items: center; width: 41px; height: 41px; border-radius: 10px; background: #2b3320; color: var(--accent); }
dl { max-width: 470px; display: grid; gap: 9px; margin: 0; }
dl div { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 16px; }
dt { color: var(--muted); }
dd { margin: 0; overflow-wrap: anywhere; }
.settings-panel > div { min-width: 0; }
.policy-options { display: grid; gap: 8px; margin-top: 12px; }
.policy-option {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  min-height: 48px;
  padding: 9px 11px;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: #171815;
  color: var(--text);
  text-align: left;
}
.policy-option:not(:disabled):hover { background: var(--surface-hover); }
.policy-option[aria-pressed="true"] { border-color: #68764d; background: #252b1e; }
.policy-option svg { color: var(--accent); flex: none; }
.policy-option small { display: block; color: var(--muted); line-height: 1.4; margin-top: 3px; }
.policy-option .policy-unavailable { color: #e5c084; }
@media (max-width: 420px) {
  .settings-panel { padding: 15px; gap: 10px; }
  .settings-icon { width: 34px; height: 34px; }
}
</style>
