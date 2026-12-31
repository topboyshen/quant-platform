import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { useStudyFile } from './useStudyFile'

it('ignores overlapping reads, clears rejected reports and allows the same file to be retried', async () => {
  const file = new File(['test'], 'local.gz')
  const open = vi.fn<(file: File) => Promise<string>>()
    .mockResolvedValueOnce('first').mockRejectedValueOnce(new Error()).mockResolvedValueOnce('retry')
  const wrapper = mount({
    setup: () => useStudyFile({}, open, { message: 'invalid' }),
    template: '<input type="file" @change="choose">',
  })
  try {
    const input = wrapper.get('input').element
    Object.defineProperty(input, 'files', { value: [file] })
    Object.defineProperty(input, 'value', { value: file.name, writable: true })
    const choose = () => input.dispatchEvent(new Event('change'))
    choose()
    choose()
    expect(input.value).toBe('')
    expect(wrapper.vm.busy).toBe(true)
    expect(open).toHaveBeenCalledTimes(1)
    await flushPromises()
    expect(wrapper.vm.report).toBe('first')
    choose()
    expect(wrapper.vm.report).toBeUndefined()
    await flushPromises()
    expect(wrapper.vm.error).toBe('invalid')
    expect(wrapper.vm.busy).toBe(false)
    choose()
    expect(wrapper.vm.error).toBe('')
    await flushPromises()
    expect(wrapper.vm.report).toBe('retry')
  } finally {
    wrapper.unmount()
  }
})
