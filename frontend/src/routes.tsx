import type { ComponentType } from 'react'
import type { RouteObject } from 'react-router-dom'

type PageModule = {
  path: string
  default: ComponentType
}

// Every file in src/pages/ that exports `path` (a react-router path pattern) and a default
// component becomes a route automatically. To add a page, create a new file in src/pages/ —
// never edit a shared route list. See docs/kb/architecture/system-overview.md.
const pages = import.meta.glob<PageModule>('./pages/*.tsx', { eager: true })

export const routes: RouteObject[] = Object.entries(pages).map(([, page]) => ({
  path: page.path,
  element: <page.default />,
}))
