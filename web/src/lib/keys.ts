/** "⌘K" on Apple keyboards, "Ctrl K" elsewhere (DESIGN §13). */
export function modKey(key: string): string {
  return /Mac|iPhone|iPad/.test(navigator.platform) ? `⌘${key}` : `Ctrl ${key}`;
}
