import { createApp } from 'vue'
import '@fontsource-variable/manrope'
import './styles.css'
import App from './App.vue'

createApp(App).mount('#app')

if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  void navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' }).catch(() => {
    // The dashboard remains usable when service workers are unavailable.
  })
}
