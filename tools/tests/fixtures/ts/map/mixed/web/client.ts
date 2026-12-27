import { render } from "./render";

export function send(name: string): string {
  return render(name) + serve(name);
}
