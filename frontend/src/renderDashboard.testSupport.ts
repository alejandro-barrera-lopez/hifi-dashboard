import { createApp, type Component } from 'vue'
import { onTestFinished } from 'vitest'
import { dashboardKey, type Dashboard } from './dashboard'

export function renderDashboard(component: Component, dashboard: Dashboard) {
  const root = document.createElement('div')
  const app = createApp(component).provide(dashboardKey, dashboard)
  app.mount(root)
  onTestFinished(() => app.unmount())
  return root
}

export function element<T extends HTMLElement = HTMLElement>(root: ParentNode, selector: string) {
  const result = root.querySelector<T>(selector)
  if (!result) throw new Error(`Missing element: ${selector}`)
  return result
}
