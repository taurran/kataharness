import type { Item, Query } from './types'

export abstract class Store {
  readonly name: string = 'store'
  protected cache: Map<string, Item> = new Map()
  private handle = { open: true }

  constructor(name: string, protected readonly limit: number = 10) {
    this.name = name
  }

  find(query: Query): Promise<Item | undefined>
  find(id: string): Promise<Item | undefined>
  async find(what: string | Query) {
    return this.cache.get(typeof what === 'string' ? what : what.text)
  }

  get size(): number { return this.cache.size }

  abstract close(): void
}
