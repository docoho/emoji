import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  route: { query: {} },
  push: vi.fn(),
  replace: vi.fn(),
  loginUser: vi.fn(),
  initiateGoogleLogin: vi.fn(),
  exchangeOAuthCode: vi.fn(),
  fetchCurrentUser: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => mocks.route,
  useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
}))

vi.mock('../src/services/api', () => ({
  loginUser: mocks.loginUser,
  initiateGoogleLogin: mocks.initiateGoogleLogin,
  exchangeOAuthCode: mocks.exchangeOAuthCode,
  fetchCurrentUser: mocks.fetchCurrentUser,
}))

import { useAuth } from '../src/composables/useAuth'
import LoginView from '../src/views/LoginView.vue'
import OAuthCallbackView from '../src/views/OAuthCallbackView.vue'


const temporaryProfileFailure = () => {
  const error = new Error('Temporarily unavailable')
  error.status = 503
  return error
}


describe('authentication flow session retention', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    sessionStorage.clear()
    useAuth().signOut()
    mocks.route.query = {}
    mocks.push.mockResolvedValue()
    mocks.replace.mockResolvedValue()
  })

  it('keeps an email login token when profile loading temporarily fails', async () => {
    mocks.loginUser.mockResolvedValue({ access_token: 'email-token' })
    mocks.fetchCurrentUser.mockRejectedValue(temporaryProfileFailure())
    const wrapper = mount(LoginView, {
      global: { stubs: { 'router-link': true } },
    })

    await wrapper.get('input[type="email"]').setValue('person@example.com')
    await wrapper.get('input[type="password"]').setValue('SecretPwd123!')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(sessionStorage.getItem('auth_token')).toBe('email-token')
    expect(useAuth().token.value).toBe('email-token')
    expect(mocks.push).toHaveBeenCalledWith('/')
  })

  it('keeps an OAuth token when profile loading temporarily fails', async () => {
    mocks.route.query = { code: 'one-time-code' }
    mocks.exchangeOAuthCode.mockResolvedValue({ access_token: 'oauth-token' })
    mocks.fetchCurrentUser.mockRejectedValue(temporaryProfileFailure())
    mount(OAuthCallbackView)
    await flushPromises()

    expect(sessionStorage.getItem('auth_token')).toBe('oauth-token')
    expect(useAuth().token.value).toBe('oauth-token')
    expect(mocks.push).toHaveBeenCalledWith('/')
  })
})
