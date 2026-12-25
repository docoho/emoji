import { beforeEach, describe, expect, it, vi } from 'vitest'

import { createCreatorEmoji, submitEmoji, updateCollection } from '../src/services/api'


const stubFetch = (status, body) => {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300,
    status,
    json: vi.fn().mockResolvedValue(body),
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const sentBody = (fetchMock) => JSON.parse(fetchMock.mock.calls[0][1].body)


describe('API error messages', () => {
  beforeEach(() => vi.restoreAllMocks())

  it('turns validation failures into readable text', async () => {
    stubFetch(422, {
      detail: [
        { loc: ['body', 'title'], msg: 'String should have at least 1 character' },
        { loc: ['body', 'keywords', 2], msg: 'String should have at most 50 characters' },
      ],
    })

    await expect(createCreatorEmoji({}, 'token')).rejects.toMatchObject({
      status: 422,
      message:
        'title: String should have at least 1 character; '
        + 'keywords.2: String should have at most 50 characters',
    })
  })

  it('keeps plain string details as they are', async () => {
    stubFetch(400, { detail: 'Emoji already exists' })

    await expect(submitEmoji({}, 'token')).rejects.toThrow('Emoji already exists')
  })

  it('uses the fallback when there is no usable detail', async () => {
    stubFetch(422, { detail: [] })

    await expect(submitEmoji({}, 'token')).rejects.toThrow('Failed to submit emoji')
  })
})


describe('collection update payload', () => {
  beforeEach(() => vi.restoreAllMocks())

  it('sends null so the server clears the description', async () => {
    const fetchMock = stubFetch(200, {})

    await updateCollection(3, { name: 'Shelf', description: null, kind: 'public' }, 'token')

    expect(sentBody(fetchMock)).toEqual({ name: 'Shelf', description: null, kind: 'public' })
  })

  it('omits the description when the caller did not provide one', async () => {
    const fetchMock = stubFetch(200, {})

    await updateCollection(3, { name: 'Shelf' }, 'token')

    expect(sentBody(fetchMock)).toEqual({ name: 'Shelf' })
  })
})
