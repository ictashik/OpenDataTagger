import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { request } from "@/api/client";
import { renderApp } from "@/test/renderApp";
import { setViewport } from "@/test/viewport";

const heading = (name: string) => screen.findByRole("heading", { level: 1, name }, { timeout: 5000 });

describe("computer layout", () => {
  it.each([
    ["/projects", "Projects", "/projects"],
    ["/", "Projects", "/projects"],
    ["/runs", "Projects", "/projects"],
    ["/projects/p1", "Data", "/projects/p1/data"],
    ["/projects/p1/data", "Data", "/projects/p1/data"],
    ["/projects/p1/columns", "Columns", "/projects/p1/columns"],
    ["/projects/p1/runs", "Runs", "/projects/p1/runs"],
    ["/projects/p1/review", "Review", "/projects/p1/review"],
    ["/runs/r1", "Run", "/runs/r1"],
    ["/fleet", "Fleet", "/fleet"],
    ["/models", "Models", "/models"],
    ["/login", "OpenDataTagger", "/login"],
  ])("%s shows %s", async (path, title, finalPath) => {
    const { router } = renderApp(path);
    expect(await heading(title)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(finalPath);
  });

  it("says when there is no such page", async () => {
    renderApp("/nowhere");
    expect(await screen.findByText("No such page")).toBeInTheDocument();
  });

  it("lists a project's screens in the rail only inside a project", async () => {
    const { router } = renderApp("/fleet");
    await heading("Fleet");
    const rail = screen.getByRole("navigation", { name: "Main" });
    expect(within(rail).queryByRole("link", { name: "Columns" })).toBeNull();

    await act(() => router.navigate("/projects/p1/columns"));
    await heading("Columns");
    for (const name of ["Data", "Columns", "Runs", "Review", "Projects", "Fleet", "Models"]) {
      expect(within(rail).getByRole("link", { name })).toBeInTheDocument();
    }
    expect(within(rail).getByRole("link", { name: "Columns" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(document.title).toBe("Columns · OpenDataTagger");
  });

  it("shows the key hints of the screen in front, and drops them after", async () => {
    const { router } = renderApp("/runs/r1");
    await heading("Run");
    const bar = screen.getByRole("contentinfo", { name: "Keyboard shortcuts" });
    expect(bar).toHaveTextContent("commands");
    expect(bar).toHaveTextContent("accept");

    await act(() => router.navigate("/fleet"));
    await heading("Fleet");
    expect(bar).toHaveTextContent("commands");
    expect(bar).not.toHaveTextContent("accept");
  });

  it("opens and closes the connect-a-phone dialog from the keyboard", async () => {
    const user = userEvent.setup();
    renderApp("/projects");
    await heading("Projects");
    const button = screen.getByRole("button", { name: "Connect a phone" });
    button.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("dialog", { name: "Connect a phone" })).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(button).toHaveFocus());
  });
});

describe("phone layout (below 768 px)", () => {
  it.each([
    ["/", "Runs", "/runs"],
    ["/projects", "Runs", "/runs"],
    ["/runs", "Runs", "/runs"],
    ["/runs/r1", "Run status", "/runs/r1"],
  ])("%s shows %s", async (path, title, finalPath) => {
    setViewport(390);
    const { router } = renderApp(path);
    expect(await heading(title)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(finalPath);
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
    expect(screen.queryByRole("contentinfo")).toBeNull();
  });

  it.each(["/projects/p1/data", "/projects/p1/columns", "/fleet", "/models"])(
    "%s says to use a computer",
    async (path) => {
      setViewport(767);
      renderApp(path);
      expect(await screen.findByText("Open on a computer to edit")).toBeInTheDocument();
    },
  );

  it("switches layout when the window crosses 768 px", async () => {
    renderApp("/runs/r1");
    await heading("Run");
    act(() => setViewport(767));
    expect(await heading("Run status")).toBeInTheDocument();
    act(() => setViewport(768));
    expect(await heading("Run")).toBeInTheDocument();
  });
});

describe("a lost session", () => {
  it("goes to the login page and remembers where it was", async () => {
    vi.stubGlobal("fetch", async () => new Response("{}", { status: 401 }));
    const { router } = renderApp("/projects/p1/columns");
    await heading("Columns");

    await act(() => request("GET", "/api/projects").catch(() => undefined));

    expect(await heading("OpenDataTagger")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");
    expect(router.state.location.search).toBe("?next=%2Fprojects%2Fp1%2Fcolumns");
  });
});
