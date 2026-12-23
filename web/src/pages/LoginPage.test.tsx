import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { renderApp } from "@/test/renderApp";
import { safeNext } from "./safeNext";

function server(status = 204) {
  const posts: { path: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    posts.push({ path: new URL(request.url).pathname, body: await request.json() });
    return status === 204
      ? new Response(null, { status })
      : new Response(JSON.stringify({ detail: "no" }), { status });
  });
  return posts;
}

const signIn = () => screen.findByRole("button", { name: "Sign in" }, { timeout: 5000 });

describe("login", () => {
  it("posts the admin token and goes back to where the visitor was", async () => {
    const posts = server();
    const user = userEvent.setup();
    const { router } = renderApp("/login?next=%2Ffleet");
    await signIn();
    await user.type(screen.getByLabelText("Admin token"), "  t-123  ");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => expect(router.state.location.pathname).toBe("/fleet"));
    expect(posts).toEqual([{ path: "/api/auth/login", body: { token: "t-123" } }]);
  });

  it("posts a typed pairing code as a code", async () => {
    const posts = server();
    const user = userEvent.setup();
    renderApp("/login");
    await signIn();
    await user.click(screen.getByRole("button", { name: "Use a pairing code instead" }));
    await user.type(screen.getByLabelText("Pairing code"), "c-42{Enter}");

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toEqual({ code: "c-42" });
  });

  it("uses the code of a pairing link once and removes it from the address", async () => {
    const posts = server();
    const { router } = renderApp("/login#code=c-42");

    await waitFor(() => expect(router.state.location.pathname).not.toBe("/login"));
    expect(posts).toEqual([{ path: "/api/auth/login", body: { code: "c-42" } }]);
    expect(router.state.location.hash).toBe("");
  });

  it("shows a refused token inline and stays", async () => {
    server(401);
    const user = userEvent.setup();
    const { router } = renderApp("/login");
    await signIn();
    await user.type(screen.getByLabelText("Admin token"), "wrong{Enter}");

    expect(await screen.findByRole("alert")).toHaveTextContent("That token was not accepted.");
    expect(router.state.location.pathname).toBe("/login");
    expect(router.state.location.search).toBe("");
  });

  it("says when the server cannot be reached", async () => {
    vi.stubGlobal("fetch", async () => {
      throw new TypeError("failed");
    });
    const user = userEvent.setup();
    renderApp("/login");
    await signIn();
    await user.type(screen.getByLabelText("Admin token"), "t-123{Enter}");

    expect(await screen.findByRole("alert")).toHaveTextContent("Cannot reach the server.");
  });
});

describe("safeNext", () => {
  it("keeps a path of this app", () => {
    expect(safeNext("/runs/r1?filter=failed")).toBe("/runs/r1?filter=failed");
  });

  it.each([
    null,
    "",
    "fleet",
    "https://example.com/",
    "//example.com/x",
    "/\\example.com",
    "/\t/example.com",
    "/.//example.com",
    "/login",
  ])("sends %j to the start", (next) => {
    expect(safeNext(next)).toBe("/");
  });
});
