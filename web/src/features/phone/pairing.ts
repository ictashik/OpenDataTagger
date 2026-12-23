/** `/login#code=…` on the given address; null when that is not a web address. */
export function pairingLink(address: string, code: string): string | null {
  try {
    const url = new URL("/login", address.trim());
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    url.hash = `code=${code}`;
    return url.href;
  } catch {
    return null;
  }
}

/** Whether another device would reach itself, not this server, at the address. */
export function onlyThisComputer(address: string): boolean {
  try {
    const host = new URL(address.trim()).hostname;
    return (
      host === "localhost" ||
      host.endsWith(".localhost") ||
      host === "[::1]" ||
      host === "0.0.0.0" ||
      /^127(\.\d+){3}$/.test(host)
    );
  } catch {
    return false;
  }
}
