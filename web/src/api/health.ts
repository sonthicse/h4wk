
export type Health = { status: string }

export async function getHealth(): Promise<Health> {
  const res = await fetch('/api/health')
  if (res.status === 503) {
    const body = await res.json().catch(() => null)
    if (typeof body?.detail === 'string') throw new Error(body.detail)
  }
  if (!res.ok) throw new Error(`GET /api/health failed: ${res.status}`)
  return res.json()
}
