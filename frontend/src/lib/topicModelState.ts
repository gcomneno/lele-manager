import type { TopicModelState } from './api'
import type { Messages } from './i18n/en'

export function modelStateText(state: TopicModelState | undefined, messages: Messages, fallback: string): string {
  switch (state) {
    case 'not-needed': return messages.healthModelNotNeeded
    case 'not-trainable': return messages.healthModelNotTrainable
    case 'missing': return messages.healthMissing
    case 'present': return messages.healthModelPresent
    case 'ready': return messages.healthOk
    case 'invalid': return messages.healthModelInvalid
    case 'unknown': return messages.healthModelUnknown
    default: return fallback
  }
}

export function modelStateWarning(state: TopicModelState | undefined, hasModel: boolean): boolean {
  return state === undefined ? !hasModel : ['missing', 'invalid', 'unknown'].includes(state)
}
