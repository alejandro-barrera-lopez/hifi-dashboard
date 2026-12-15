import { AudioLines, Bluetooth, LibraryBig, Cast } from '@lucide/vue'
import type { SourceId } from '../types'

export const sourceIcons = {
  spotify: AudioLines,
  navidrome: LibraryBig,
  bluetooth: Bluetooth,
  youtube: Cast,
} satisfies Record<SourceId, typeof AudioLines>
