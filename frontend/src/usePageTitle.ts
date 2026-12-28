import { useEffect } from 'react'

export function formatPageTitle(page: string): string {
  return `${page} — Opentap`
}

export function usePageTitle(page: string): void {
  useEffect(() => {
    document.title = formatPageTitle(page)
  }, [page])
}
