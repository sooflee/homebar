import { expect, test } from '@playwright/test'

import { API_LATENCY_BUDGET_MS, API_LATENCY_ENDPOINTS, measureWarmLatency } from './apiLatency'

const API_BASE_URL = 'http://127.0.0.1:8100'

for (const endpoint of API_LATENCY_ENDPOINTS) {
  test(`${endpoint.name} API latency stays within budget`, async ({ request }) => {
    const url = `${API_BASE_URL}${endpoint.path}`
    const { medianMs, sampleMs } = await measureWarmLatency(request, url)
    const roundedSamples = sampleMs.map((ms) => Number(ms.toFixed(1)))

    console.log(
      `API latency ${endpoint.path}: median ${medianMs.toFixed(1)}ms ` +
        `(samples: [${roundedSamples.join(', ')}])`,
    )

    const detail =
      `API latency for ${endpoint.path}: median ${medianMs.toFixed(1)}ms ` +
      `exceeds budget ${API_LATENCY_BUDGET_MS}ms ` +
      `(samples: [${roundedSamples.join(', ')}])`

    expect(medianMs, detail).toBeGreaterThan(0)
    expect(medianMs, detail).toBeLessThanOrEqual(API_LATENCY_BUDGET_MS)
  })
}
