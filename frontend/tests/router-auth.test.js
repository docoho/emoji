import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  fetchCurrentUser: vi.fn(),
}))

vi.mock('../src/services/api', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    fetchCurrentUser: mocks.fetchCurrentUser,
  }
})

import { useAuth } from '../src/composables/useAuth'
import { useToast } from '../src/composables/useToast'
import router from '../src/router/index'


const apiError = (status) => {
  const error = new Error(`Request failed with ${status}`)
  error.status = status
  return error
}


describe('administrator route session handling', () => {
  beforeEach(async () => {
    vi.clearAllMocks()
    sessionStorage.clear()
    useAuth().signOut()
    useToast().toasts.value = []
    await router.replace('/')
  })

  it('keeps the token when administrator verification is temporarily unavailable', async () => {
    useAuth().setSession({ token: 'kept-token', user: null })
    mocks.fetchCurrentUser.mockRejectedValue(apiError(503))

    await router.push('/admin')

    expect(router.currentRoute.value.name).toBe('home')
    expect(useAuth().token.value).toBe('kept-token')
    expect(sessionStorage.getItem('auth_token')).toBe('kept-token')
    expect(useToast().toasts.value.at(-1).message).toContain('session was kept')
  })

  it('clears the token when administrator verification rejects the session', async () => {
    useAuth().setSession({ token: 'rejected-token', user: null })
    mocks.fetchCurrentUser.mockRejectedValue(apiError(401))

    await router.push('/admin')

    expect(router.currentRoute.value.name).toBe('login')
    expect(useAuth().token.value).toBe('')
    expect(sessionStorage.getItem('auth_token')).toBeNull()
  })
})
