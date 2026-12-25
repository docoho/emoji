import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useAuth } from '../src/composables/useAuth'
import { fetchCurrentUser } from '../src/services/api'


const response = (status, body) => ({
  ok: status >= 200 && status < 300,
  status,
  json: vi.fn().mockResolvedValue(body),
})


describe('fetchCurrentUser authentication failures', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    sessionStorage.clear()
    useAuth().signOut()
  })

  it('returns the current user on success', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(200, { id: 7 })))

    await expect(fetchCurrentUser('valid-token')).resolves.toEqual({ id: 7 })
  })

  it('clears the session only when the server rejects the token', async () => {
    useAuth().setSession({ token: 'rejected-token', user: { id: 7 } })
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(response(401, { detail: 'Could not validate credentials' })),
    )

    await expect(fetchCurrentUser('rejected-token')).rejects.toMatchObject({ status: 401 })
    expect(sessionStorage.getItem('auth_token')).toBeNull()
    expect(useAuth().token.value).toBe('')
  })

  it('preserves the session on a server error', async () => {
    useAuth().setSession({ token: 'kept-token', user: null })
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(response(503, { detail: 'Temporarily unavailable' })),
    )

    await expect(fetchCurrentUser('kept-token')).rejects.toMatchObject({ status: 503 })
    expect(sessionStorage.getItem('auth_token')).toBe('kept-token')
    expect(useAuth().token.value).toBe('kept-token')
  })

  it('preserves the session on a network failure', async () => {
    useAuth().setSession({ token: 'kept-token', user: null })
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Network failed')))

    await expect(fetchCurrentUser('kept-token')).rejects.toThrow('Network failed')
    expect(sessionStorage.getItem('auth_token')).toBe('kept-token')
  })
})
