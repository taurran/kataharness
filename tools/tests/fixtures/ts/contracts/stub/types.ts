export interface Item {
  id: string;
  tags: readonly string[];
  kind: Kind;
}

export type Query = { text: string, kind?: Kind };

export const enum Kind { Note = 1, Task = Note << 1 }
