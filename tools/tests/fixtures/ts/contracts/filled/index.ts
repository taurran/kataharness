/* The same contract after the provider filled the bodies and a formatter ran. */
import type { Store } from './store.js'
import type { Item } from './types'
import { readFile } from 'node:fs/promises'

const cache = new Map()

export { Store } from './store.js'
export type { Item, Query as Search } from './types'
export * as limits from './limits'
export * from 'zod'

interface Options { mode: 'fast' | 'safe', retries?: number }

function helper(text) { return text.trim() }

export default function open(
  path: string,
  options?: Options, // how to open it
): Promise<Store>
export default function open(path: string, readOnly: true): Promise<Store>
export default async function open(path: string, options = {}) {
  cache.set(path, await readFile(path))
  return cache.get(path)
}

export const parse = (
  text: string,
): Item[] => JSON.parse(helper(text))
