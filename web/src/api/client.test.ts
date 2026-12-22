import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, onUnauthorized, request } from "./client";

const reply = (status: number, body?: unknown) =>
  vi.stubGlobal(
    "fetch",
    async () => new Response(body === undefined ? null : JSON.stringify(body), { status }),
  );

const unsubscribe: (() => void)[] = [];
afterEach(() => unsubscribe.splice(0).forEach((off) => off()));

function watchSession() {
  const lost = vi.fn();
  unsubscribe.push(onUnauthorized(lost));
  return lost;
}

describe("request", () => {
  it("returns the JSON body, or nothing for an empty reply", async () => {
    reply(200, { ok: true });
    await expect(request("GET", "/api/status")).resolves.toEqual({ ok: true });
    reply(204);
    await expect(request("POST", "/api/runs/r1/pause")).resolves.toBeUndefined();
  });

  it("sends the body as JSON to the same origin with the session cookie", async () => {
    const fetch = vi.fn<(request: Request) => Promise<Response>>(
      async () => new Response(null, { status: 204 }),
    );
    vi.stubGlobal("fetch", fetch);
    await request("POST", "/api/auth/pair", { a: 1 });
    const sent = fetch.mock.calls[0][0];
    expect(sent.url).toBe(`${window.location.origin}/api/auth/pair`);
    expect(sent.credentials).toBe("same-origin");
    expect(sent.headers.get("content-type")).toBe("application/json");
    await expect(sent.json()).resolves.toEqual({ a: 1 });
  });

  it.each([
    [{ detail: "Name already used." }, "Name already used."],
    [{ detail: [{ msg: "field required" }, { msg: "too long" }] }, "field required; too long"],
    [undefined, "The server answered 500."],
  ])("turns an error reply into an ApiError", async (body, message) => {
    reply(500, body);
    await expect(request("GET", "/api/status")).rejects.toMatchObject({ status: 500, message });
  });

  it("reports an unreachable server as status 0", async () => {
    vi.stubGlobal("fetch", async () => {
      throw new TypeError("connection refused");
    });
    await expect(request("GET", "/api/status")).rejects.toMatchObject({
      status: 0,
      message: "Cannot reach the server.",
    });
  });

  it("announces a lost session on 401, but not for a refused login", async () => {
    const lost = watchSession();
    reply(401);
    await expect(request("POST", "/api/auth/login", {})).rejects.toBeInstanceOf(ApiError);
    expect(lost).not.toHaveBeenCalled();
    await expect(request("GET", "/api/status")).rejects.toMatchObject({ status: 401 });
    expect(lost).toHaveBeenCalledTimes(1);
  });
});

describe("api", () => {
  it("has the same error handling as request", async () => {
    const lost = watchSession();
    reply(401, { detail: "Sign in." });
    // The routes are typed once the server has them; any path does here.
    const get = api.GET as unknown as (path: string) => Promise<unknown>;
    await expect(get("/api/projects")).rejects.toMatchObject({ status: 401, message: "Sign in." });
    expect(lost).toHaveBeenCalledTimes(1);
  });
});
