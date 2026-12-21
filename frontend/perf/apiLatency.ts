import type { APIRequestContext } from '@playwright/test'

export const API_LATENCY_BUDGET_MS = 500

export const API_LATENCY_ENDPOINTS = [
  { name: 'health', path: '/api/health' },
  { name: 'bar menu', path: '/api/bars/demo-bar' },
  { name: 'guest orders', path: '/api/bars/demo-bar/orders?guest_token=demo-guest-token' },
] as const

export interface WarmLatencyOptions {
  warmup?: number
  samples?: number
}

export interface WarmLatencyResult {
  medianMs: number
  sampleMs: number[]
}

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b)
  const middle = Math.floor(sorted.length / 2)
  return sorted.length % 2 === 1 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2
}

export async function measureWarmLatency(
  request: APIRequestContext,
  url: string,
  options: WarmLatencyOptions = {},
): Promise<WarmLatencyResult> {
  const warmup = options.warmup ?? 2
  const samples = options.samples ?? 5

  for (let i = 0; i < warmup; i++) {
    const response = await request.get(url)
    if (response.status() !== 200) {
      throw new Error(`${url} warm-up returned status ${response.status()} (expected 200)`)
    }
  }

  const sampleMs: number[] = []
  for (let i = 0; i < samples; i++) {
    const start = performance.now()
    const response = await request.get(url)
    const elapsed = performance.now() - start
    if (response.status() !== 200) {
      throw new Error(`${url} returned status ${response.status()} (expected 200)`)
    }
    sampleMs.push(elapsed)
  }

  return { medianMs: median(sampleMs), sampleMs }
}
