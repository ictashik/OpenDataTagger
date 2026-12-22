/** jsdom has no matchMedia. This one answers max-width queries for a set width. */
let width = 1440;
const listeners = new Set<() => void>();

export function setViewport(next: number): void {
  width = next;
  listeners.forEach((listener) => listener());
}

export function installMatchMedia(): void {
  window.matchMedia = (query: string) => {
    const max = /max-width:\s*(\d+)px/.exec(query);
    return {
      get matches() {
        return max ? width <= Number(max[1]) : false;
      },
      media: query,
      addEventListener: (_type: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_type: string, listener: () => void) => listeners.delete(listener),
    } as unknown as MediaQueryList;
  };
}
