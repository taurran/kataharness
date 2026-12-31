import type { Greeting } from "@util";
import { startWorker } from "./worker.mjs";

export enum Color {
  Red,
  Green,
}

export interface Shape {
  area(): number;
}

export class Circle implements Shape {
  constructor(private readonly radius: number) {}

  area(): number {
    return Math.PI * this.radius ** 2;
  }

  describe = (greeting: Greeting): string => `${greeting} ${this.area()}`;
}

export function parse(input: string): Shape;
export function parse(input: number): Shape;
export function parse(input: string | number): Shape {
  startWorker();
  return new Circle(Number(input));
}
