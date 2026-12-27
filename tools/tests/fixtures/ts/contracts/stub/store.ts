import type { Item, Query } from "./types";

export abstract class Store {
  readonly name: string;
  protected cache: Map<string, Item>;
  private handle;

  constructor(name: string, protected readonly limit: number = 10) {
    throw new Error("not built");
  }

  find(query: Query): Promise<Item | undefined>;
  find(id: string): Promise<Item | undefined>;
  find(what: unknown): Promise<Item | undefined> {
    throw new Error("not built");
  }

  get size(): number {
    throw new Error("not built");
  }

  abstract close(): void;
}
