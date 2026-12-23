import { useEffect } from 'react'

export function formatPageTitle(page: string): string {
  return `${page} — Homebar`
}

export function usePageTitle(page: string): void {
  useEffect(() => {
    document.title = formatPageTitle(page)
  }, [page])
}
