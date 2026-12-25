import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  fetchCreatorEmojis: vi.fn(),
  fetchCreatorAnalytics: vi.fn(),
  updateCurrentUserProfile: vi.fn(),
}))

vi.mock('vue-router', () => ({ RouterLink: { template: '<a><slot /></a>' } }))

vi.mock('../src/services/api', () => ({
  createCreatorEmoji: vi.fn(),
  deleteEmoji: vi.fn(),
  duplicateCreatorEmoji: vi.fn(),
  fetchCreatorAnalytics: mocks.fetchCreatorAnalytics,
  fetchCreatorEmojis: mocks.fetchCreatorEmojis,
  submitCreatorEmoji: vi.fn(),
  updateCreatorEmoji: vi.fn(),
  updateCurrentUserProfile: mocks.updateCurrentUserProfile,
}))

import CollectionForm from '../src/components/CollectionForm.vue'
import { useAuth } from '../src/composables/useAuth'
import CreatorDashboardView from '../src/views/CreatorDashboardView.vue'


const mountProfileForm = async () => {
  const wrapper = mount(CreatorDashboardView)
  await flushPromises()
  if (!wrapper.find('.profile-form').exists()) {
    const tab = wrapper.findAll('button').find((button) => /profile/i.test(button.text()))
    await tab.trigger('click')
  }
  return wrapper
}


describe('clearing optional fields', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    sessionStorage.clear()
    useAuth().signOut()
    mocks.fetchCreatorEmojis.mockResolvedValue({ items: [] })
    mocks.fetchCreatorAnalytics.mockResolvedValue({ top_emojis: [] })
  })

  it('submits null when the collection description is emptied', async () => {
    const wrapper = mount(CollectionForm, {
      props: { collection: { name: 'Shelf', description: 'Old notes', kind: 'public' } },
    })

    await wrapper.get('textarea').setValue('  ')
    await wrapper.get('form').trigger('submit')

    expect(wrapper.emitted('submit')[0][0]).toEqual({
      name: 'Shelf',
      description: null,
      kind: 'public',
    })
  })

  it('submits null for an emptied bio and keeps the other profile fields', async () => {
    const profile = { id: 1, display_name: 'Owner', avatar_url: 'https://x.test/a.png', bio: 'Hi' }
    useAuth().setSession({ token: 'token', user: profile })
    mocks.updateCurrentUserProfile.mockResolvedValue({ ...profile, bio: null })
    const wrapper = await mountProfileForm()

    await wrapper.get('.profile-form textarea').setValue('')
    await wrapper.get('.profile-form').trigger('submit')
    await flushPromises()

    expect(mocks.updateCurrentUserProfile).toHaveBeenCalledWith(
      { display_name: 'Owner', avatar_url: 'https://x.test/a.png', bio: null },
      'token',
    )
  })

  it('refuses to save a profile form that was never populated', async () => {
    useAuth().setSession({ token: 'token', user: null })
    const wrapper = await mountProfileForm()

    await wrapper.get('.profile-form').trigger('submit')
    await flushPromises()

    expect(mocks.updateCurrentUserProfile).not.toHaveBeenCalled()
  })
})
