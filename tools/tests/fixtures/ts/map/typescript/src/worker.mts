export async function startWorker(): Promise<void> {
  await import("./shapes.ts");
  onlyDeclared(greet("worker"));
}
