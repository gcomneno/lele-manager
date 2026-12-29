export type Route =
  | { view: 'dashboard' }
  | { view: 'browse' }
  | { view: 'detail'; id: string }
  | { view: 'editor'; id?: string; fromId?: string }
  | { view: 'vault' }
  | { view: 'ops' }
  | { view: 'duplicates' }
  | { view: 'contradictions' }
  | { view: 'stats' }
  | { view: 'timeline' }
  | { view: 'tritalele' }
  | { view: 'settings' }
  | { view: 'about' }

export function parseRoute(hash = location.hash): Route {
  const path = hash.replace(/^#/, '') || '/'

  if (path === '/') return { view: 'dashboard' }
  if (path === '/browse') return { view: 'browse' }
  if (path === '/ops') return { view: 'ops' }
  if (path === '/duplicates') return { view: 'duplicates' }
  if (path === '/contradictions') return { view: 'contradictions' }
  if (path === '/vault') return { view: 'vault' }
  if (path === '/stats') return { view: 'stats' }
  if (path === '/timeline') return { view: 'timeline' }
  if (path === '/tritalele') return { view: 'tritalele' }
  if (path === '/settings') return { view: 'settings' }
  if (path === '/about') return { view: 'about' }
  if (path === '/editor') return { view: 'editor' }
  const inheritanceMatch = path.match(/^\/editor\?from=([^&]+)$/)
  if (inheritanceMatch) {
    try {
      return { view: 'editor', fromId: decodeURIComponent(inheritanceMatch[1]) }
    } catch {
      return { view: 'editor' }
    }
  }

  const editorMatch = path.match(/^\/editor\/(.+)$/)
  if (editorMatch) return { view: 'editor', id: decodeURIComponent(editorMatch[1]) }

  const detailMatch = path.match(/^\/lesson\/(.+)$/)
  if (detailMatch) return { view: 'detail', id: decodeURIComponent(detailMatch[1]) }

  return { view: 'dashboard' }
}

export function routeToHash(route: Route): string {
  switch (route.view) {
    case 'dashboard':
      return '#/'
    case 'browse':
      return '#/browse'
    case 'ops':
      return '#/ops'
    case 'duplicates':
      return '#/duplicates'
    case 'contradictions':
      return '#/contradictions'
    case 'vault':
      return '#/vault'
    case 'stats':
      return '#/stats'
    case 'timeline':
      return '#/timeline'
    case 'tritalele':
      return '#/tritalele'
    case 'settings':
      return '#/settings'
    case 'about':
      return '#/about'
    case 'editor':
      if (route.id) return `#/editor/${encodeURIComponent(route.id)}`
      return route.fromId ? `#/editor?from=${encodeURIComponent(route.fromId)}` : '#/editor'
    case 'detail':
      return `#/lesson/${encodeURIComponent(route.id)}`
  }
}

export function navigate(route: Route): void {
  const next = routeToHash(route)
  if (location.hash !== next) {
    location.hash = next.slice(1)
  }
}
