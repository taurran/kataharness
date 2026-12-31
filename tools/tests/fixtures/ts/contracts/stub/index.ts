// The contract as frozen: signatures only.
export { Store } from "./store.js";
export type { Item, Query as Search } from "./types";
export * as limits from "./limits";
export * from "zod";

export default function open(path: string, options?: Options): Promise<Store>;
export default function open(path: string, readOnly: true): Promise<Store>;
export default async function open(path: any, options?: any): Promise<any> {
  throw new Error("not built");
}

export const parse = (text: string): Item[] => {
  throw new Error("not built");
};

import type { Store } from "./store.js";
import type { Item } from "./types";

interface Options {
  mode: "fast" | "safe";
  retries?: number;
}
