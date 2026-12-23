/** What the tests and the server script agree on. */
import { randomUUID } from "node:crypto";

export const PORT = Number(process.env.ODT_E2E_PORT ?? 48650);

// The server's admin token: new for every run. The workers inherit it from the
// process that read the config and started the server.
export const TOKEN = (process.env.ODT_E2E_TOKEN ??= randomUUID());

export const FAST_MACHINE = `http://127.0.0.1:${PORT + 1}`;
export const SLOW_MACHINE = `http://127.0.0.1:${PORT + 2}`;
export const IMAGE_MACHINE = `http://127.0.0.1:${PORT + 3}`;
