<script setup lang="ts">
import { Activity, AudioLines, Bluetooth, CircleAlert, FlaskConical, House, LockKeyhole, RadioReceiver, RotateCw, Settings2, Usb, WifiOff, X } from '@lucide/vue'
import { nextTick, onMounted, onUnmounted, provide, ref } from 'vue'
import { createDashboard, dashboardKey } from './dashboard'
import { labels as t } from './strings'
import DevicesView from './views/DevicesView.vue'
import HomeView from './views/HomeView.vue'
import SettingsView from './views/SettingsView.vue'
import SystemView from './views/SystemView.vue'

const dashboard = createDashboard()
provide(dashboardKey, dashboard)
const { state, loading, connected, error, refresh, canControl } = dashboard

const pages = {
  inicio: { icon: House, view: HomeView },
  dispositivos: { icon: Bluetooth, view: DevicesView },
  sistema: { icon: Activity, view: SystemView },
  ajustes: { icon: Settings2, view: SettingsView },
}
type Page = keyof typeof pages

function currentPage(): Page {
  const name = window.location.hash.slice(2)
  return Object.prototype.hasOwnProperty.call(pages, name) ? name as Page : 'inicio'
}

const page = ref(currentPage())
const main = ref<HTMLElement>()

async function changePage() {
  const next = currentPage()
  if (next === page.value) return
  page.value = next
  document.title = `${t.nav[page.value]} · ${t.brand}`
  await nextTick()
  window.scrollTo(0, 0)
  const heading = main.value?.querySelector<HTMLElement>('h1')
  const focusTarget = heading ?? main.value
  focusTarget?.focus()
}

onMounted(() => {
  document.title = `${t.nav[page.value]} · ${t.brand}`
  window.addEventListener('hashchange', changePage)
})
onUnmounted(() => window.removeEventListener('hashchange', changePage))
</script>

<template>
  <a class="skip-link" href="#main-content" @click.prevent="main?.focus()">{{ t.skip }}</a>
  <div class="app-shell">
    <aside class="sidebar">
      <a class="wordmark" href="#/inicio">
        <span class="logo"><AudioLines :size="24" :stroke-width="2.15" aria-hidden="true" /></span>
        <span>{{ t.brand }}</span>
      </a>

      <nav class="navigation" :aria-label="t.menu">
        <a
          v-for="(item, key) in pages"
          :key="key"
          :href="'#/' + key"
          :aria-current="page === key ? 'page' : undefined"
        >
          <component :is="item.icon" :size="19" :stroke-width="1.85" aria-hidden="true" />
          <span>{{ t.nav[key] }}</span>
        </a>
      </nav>

      <div v-if="state?.dac.name" class="sidebar-output">
        <span class="output-icon"><Usb :size="17" aria-hidden="true" /></span>
        <div><span>{{ t.output }}</span><strong>{{ state.dac.name }}</strong></div>
      </div>
    </aside>

    <div class="workspace">
      <header class="topbar">
        <a class="wordmark mobile-brand" href="#/inicio">
          <span class="logo"><AudioLines :size="20" :stroke-width="2.15" aria-hidden="true" /></span>
          <span>{{ t.brand }}</span>
        </a>
        <div class="top-device">
          <RadioReceiver :size="19" aria-hidden="true" />
          <span>{{ state?.device_name ?? t.device }}</span>
        </div>
        <a v-if="state" class="mode-badge" :class="{ 'demo-badge': state.mode === 'demo' }" href="#/ajustes">
          <FlaskConical v-if="state.mode === 'demo'" :size="15" aria-hidden="true" />
          <LockKeyhole v-else :size="15" aria-hidden="true" />
          {{ state.mode === 'demo' ? t.demo : canControl ? t.operator : t.live }}
        </a>
      </header>

      <main id="main-content" ref="main" class="main-content" tabindex="-1">
        <div v-if="state">
          <div v-if="!connected" class="notice stale-notice" role="status">
            <WifiOff :size="18" aria-hidden="true" />
            <span>{{ t.stale }}</span>
            <button type="button" class="action-button" @click="refresh">{{ t.retry }}</button>
          </div>
          <component :is="pages[page].view" />
        </div>
        <div v-else class="empty-state panel" :role="loading ? 'status' : 'alert'">
          <RadioReceiver v-if="loading" :size="35" aria-hidden="true" />
          <WifiOff v-else :size="35" aria-hidden="true" />
          <h1>{{ loading ? t.loading : t.loadError }}</h1>
          <button v-if="!loading" type="button" class="action-button" @click="refresh">
            <RotateCw :size="16" aria-hidden="true" /> {{ t.retry }}
          </button>
        </div>
      </main>
    </div>
  </div>
  <div v-if="error" class="notice toast" role="alert">
    <CircleAlert :size="18" aria-hidden="true" />
    <span>{{ error }}</span>
    <button type="button" class="icon-button" :aria-label="t.close" @click="error = ''"><X :size="17" aria-hidden="true" /></button>
  </div>
</template>
