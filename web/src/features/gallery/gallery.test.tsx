import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { GalleryCell } from "@/features/images/data";
import { image, imageCell } from "@/features/images/testing";
import { renderApp } from "@/test/renderApp";

const slow = { timeout: 5000 };

interface Sent {
  method: string;
  path: string;
  query: URLSearchParams;
  body: unknown;
}

/** An in-memory gallery: the routes of §26 the screen uses, and what they were sent. */
function fakeGallery(start: GalleryCell[], over: { reviewedElsewhere?: number[] } = {}) {
  let items = start;
  const sent: Sent[] = [];
  const passes = (item: GalleryCell, filter: string) =>
    filter === "failed"
      ? item.status === "failed"
      : filter === "unreviewed"
        ? item.status === "done" && !item.review
        : filter === "approved"
          ? ["accept", "edit"].includes(item.review?.action ?? "")
          : filter === "rejected"
            ? item.review?.action === "reject"
            : true;
  const change = (id: number, with_: Partial<GalleryCell>) => {
    items = items.map((item) => (item.cell_id === id ? { ...item, ...with_ } : item));
  };

  vi.stubGlobal("fetch", async (request: Request) => {
    const url = new URL(request.url);
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text ? JSON.parse(text) : undefined;
    sent.push({ method: request.method, path: url.pathname, query: url.searchParams, body });
    let match;
    if (url.pathname === "/api/images") {
      const filter = url.searchParams.get("filter") ?? "all";
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const found = items.filter((item) => passes(item, filter));
      const count = (name: string) => items.filter((item) => passes(item, name)).length;
      return Response.json({
        total: found.length,
        offset,
        counts: {
          all: count("all"),
          failed: count("failed"),
          unreviewed: count("unreviewed"),
          approved: count("approved"),
          rejected: count("rejected"),
        },
        items: found.slice(offset, offset + Number(url.searchParams.get("limit") ?? 60)),
      });
    }
    if (url.pathname === "/api/status") return Response.json({ engine_running: true, runs: [] });
    if (url.pathname === "/api/projects") return Response.json([{ id: "p1", name: "Field notes" }]);
    if (url.pathname === "/api/projects/p1/runs") return Response.json([{ id: "r1", number: 1 }]);
    if (url.pathname === "/api/images/zip")
      return new Response("zip bytes", {
        headers: { "content-disposition": 'attachment; filename="Field-notes-images.zip"' },
      });
    if ((match = /^\/api\/cells\/(\d+)\/review$/.exec(url.pathname))) {
      const { action, value } = body as { action: "accept" | "edit" | "reject"; value?: string };
      const id = Number(match[1]);
      const item = items.find((i) => i.cell_id === id)!;
      change(id, {
        review: { action, value: value ?? null },
        shown:
          action === "edit"
            ? item.images.find((i) => i.file === value)!.id
            : action === "reject"
              ? null
              : item.images[0].id,
      });
      return Response.json({ id });
    }
    if (url.pathname === "/api/cells/rerun") {
      const { cell_ids } = body as { cell_ids: number[] };
      for (const id of cell_ids) change(id, { status: "pending", review: null, shown: null });
      return Response.json({ rerun: cell_ids, refused: [] });
    }
    if ((match = /^\/api\/cells\/(\d+)$/.exec(url.pathname))) {
      const id = Number(match[1]);
      const review = over.reviewedElsewhere?.includes(id)
        ? { action: "edit", value: "files/p1/images/other.png" }
        : items.find((i) => i.cell_id === id)!.review;
      return Response.json({ id, review });
    }
    return Response.json({ detail: `no fake for ${url.pathname}` }, { status: 404 });
  });

  return {
    sent,
    posts: () => sent.filter((s) => s.method !== "GET").map((s) => [s.path, s.body]),
  };
}

const two = [image("first"), image("second")];

async function open(path = "/projects/p1/gallery") {
  const user = userEvent.setup();
  const app = renderApp(path);
  await screen.findByRole("list", { name: "Pictures" }, slow);
  return { user, ...app };
}

const cards = () =>
  within(screen.getByRole("list", { name: "Pictures" }))
    .getAllByRole("listitem")
    .map((item) => within(item).getByRole("group"));

describe("the gallery", () => {
  beforeEach(() => {
    // jsdom follows no download.
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    Object.assign(URL, { createObjectURL: () => "blob:zip", revokeObjectURL: () => {} });
  });

  it("shows pictures with their state in words, and filters by asking the server", async () => {
    const server = fakeGallery([
      imageCell(1, { label: "heron" }),
      imageCell(2, { review: { action: "accept", value: null } }),
      imageCell(3, { status: "failed", error: "out of memory", images: [], shown: null }),
    ]);
    const { user } = await open();
    expect(cards().map((card) => card.getAttribute("aria-label"))).toEqual([
      "heron, portrait: unreviewed",
      "Row 2, portrait: approved",
      "Row 3, portrait: failed",
    ]);
    expect(within(cards()[0]).getByRole("img")).toHaveAttribute("src", "/api/images/img1/file");
    expect(cards()[2]).toHaveTextContent("✕ out of memory");
    const show = screen.getByRole("group", { name: "Show" });
    expect(within(show).getByRole("button", { name: /Approved/ })).toHaveTextContent("Approved1");

    await user.click(within(show).getByRole("button", { name: /Failed/ }));
    await waitFor(() => expect(cards()).toHaveLength(1));
    const asked = server.sent.filter((s) => s.path === "/api/images").at(-1)!;
    expect(Object.fromEntries(asked.query)).toMatchObject({ filter: "failed", project_id: "p1" });
    // The pressed button keeps the focus: the view was not thrown away.
    expect(within(show).getByRole("button", { name: /Failed/ })).toHaveFocus();
    // Looking changed nothing (I5).
    expect(server.posts()).toEqual([]);
  });

  it("approves and rejects from the keyboard, moving between cards", async () => {
    const server = fakeGallery([imageCell(1), imageCell(2)]);
    const { user } = await open();
    await user.keyboard("ax");
    expect(server.posts()).toEqual([]); // no card is current yet

    await user.keyboard("l");
    expect(cards()[0]).toHaveFocus();
    await user.keyboard("a");
    await waitFor(() => expect(cards()[0]).toHaveAccessibleName("Row 1, portrait: approved"), slow);
    await user.keyboard("l");
    expect(cards()[1]).toHaveFocus();
    await user.keyboard("x");
    await waitFor(() => expect(cards()[1]).toHaveAccessibleName("Row 2, portrait: rejected"), slow);
    await user.keyboard("h");
    expect(cards()[0]).toHaveFocus();
    expect(server.posts()).toEqual([
      ["/api/cells/1/review", { action: "accept" }],
      ["/api/cells/2/review", { action: "reject" }],
    ]);
  });

  it("does not undo a choice when approving (§5)", async () => {
    const server = fakeGallery([
      imageCell(1, { images: two, shown: "second", review: { action: "edit", value: two[1].file } }),
    ]);
    const { user } = await open();
    await user.keyboard("la");
    const approve = within(cards()[0]).getByRole("button", { name: "Approve" });
    expect(approve).toHaveAttribute("aria-disabled", "true");
    await user.click(approve);
    expect(server.posts()).toEqual([]);
  });

  it("does not send an accept over a choice made elsewhere since the page was read", async () => {
    const server = fakeGallery([imageCell(1)], { reviewedElsewhere: [1] });
    const { user } = await open();
    await user.keyboard("la");
    expect(await screen.findByRole("alert", {}, slow)).toHaveTextContent("reviewed elsewhere");
    expect(server.posts()).toEqual([]);
  });

  it("approves a rejected cell by naming the picture on the card", async () => {
    const rejected = imageCell(1, {
      images: two,
      shown: null,
      review: { action: "reject", value: null },
    });
    const server = fakeGallery([rejected]);
    const { user } = await open();
    await user.keyboard("la");
    await waitFor(
      () =>
        expect(server.posts()).toEqual([
          ["/api/cells/1/review", { action: "edit", value: two[1].file }],
        ]),
      slow,
    );
  });

  it("retries one cell with R, or with the same seed with S, asking before a review goes", async () => {
    const server = fakeGallery([
      imageCell(1),
      imageCell(2, { review: { action: "accept", value: null } }),
    ]);
    const { user } = await open();
    await user.keyboard("lr");
    await waitFor(() => expect(cards()[0]).toHaveAccessibleName(/queued/), slow);
    await user.keyboard("ls");
    const asked = await screen.findByRole("dialog", { name: "Make this cell again?" });
    expect(server.posts()).toHaveLength(1);
    await user.click(within(asked).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(server.posts()).toHaveLength(2), slow);
    expect(server.posts()).toEqual([
      ["/api/cells/rerun", { cell_ids: [1], same_seed: false }],
      ["/api/cells/rerun", { cell_ids: [2], same_seed: true }],
    ]);
  });

  it("selects with Space, then retries or zips the selection", async () => {
    const server = fakeGallery([imageCell(1), imageCell(2), imageCell(3)]);
    const { user } = await open();
    await user.keyboard("l ");
    await user.keyboard("ll ");
    const bar = screen.getByRole("group", { name: "Selection" });
    expect(bar).toHaveTextContent("2 selected");

    await user.click(within(bar).getByRole("button", { name: "Zip selected" }));
    await waitFor(
      () => expect(server.posts()).toEqual([["/api/images/zip", { cell_ids: [1, 3] }]]),
      slow,
    );
    await waitFor(() => expect(HTMLAnchorElement.prototype.click).toHaveBeenCalled(), slow);

    await user.click(within(bar).getByRole("button", { name: "Retry with the same seed" }));
    await waitFor(() => expect(bar).toHaveTextContent("0 selected"), slow);
    expect(server.posts().at(-1)).toEqual([
      "/api/cells/rerun",
      { cell_ids: [1, 3], same_seed: true },
    ]);
    expect(screen.getByText("2 cells queued with the same seed.")).toBeVisible();
  });

  it("retries every failed cell, on whatever page it is", async () => {
    const failed = Array.from({ length: 3 }, (_, i) =>
      imageCell(i + 1, { status: "failed", images: [], shown: null, error: "no memory" }),
    );
    const server = fakeGallery([...failed, imageCell(4)]);
    const { user } = await open();
    await user.click(screen.getByRole("button", { name: "Retry all failed (3)" }));
    await waitFor(
      () =>
        expect(server.posts()).toEqual([
          ["/api/cells/rerun", { cell_ids: [1, 2, 3], same_seed: false }],
        ]),
      slow,
    );
  });

  it("opens large with Enter, looks at candidates with the arrows and chooses one", async () => {
    const server = fakeGallery([imageCell(1, { images: two, shown: "first" }), imageCell(2)]);
    const { user } = await open();
    await user.keyboard("l{Enter}");
    const large = await screen.findByRole("dialog", {}, slow);
    expect(within(large).getByRole("img", { name: /Picture 1 of row 1/ })).toBeVisible();
    expect(large).toHaveTextContent("A drawing for first");
    expect(large).toHaveTextContent("512 × 768");
    expect(within(large).getByRole("button", { name: /^Approve/ })).toBeVisible();

    await user.keyboard("{ArrowRight}");
    expect(within(large).getByRole("img", { name: /Picture 2 of row 1/ })).toHaveAttribute(
      "src",
      "/api/images/second/file",
    );
    await user.keyboard("a");
    await waitFor(() => expect(large).toHaveTextContent("approved: picture chosen"), slow);
    expect(server.posts()).toEqual([
      ["/api/cells/1/review", { action: "edit", value: two[1].file }],
    ]);
    // A again sends nothing: it is approved, and an accept would undo the choice.
    await user.keyboard("a");
    expect(server.posts()).toHaveLength(1);

    await user.keyboard("j");
    expect(within(large).getByRole("img", { name: /of row 2/ })).toBeVisible();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    // Back on the card last looked at.
    expect(cards()[1]).toHaveFocus();
  });

  it("covers every project from All images, naming each and zipping all", async () => {
    const server = fakeGallery([imageCell(1)]);
    const { user } = await open("/gallery");
    expect(screen.getByRole("heading", { name: "All images" })).toBeVisible();
    expect(cards()[0]).toHaveTextContent("Field notes");
    const asked = server.sent.find((s) => s.path === "/api/images")!;
    expect(asked.query.get("project_id")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Zip everything" }));
    await waitFor(() => expect(server.posts()).toEqual([["/api/images/zip", {}]]), slow);
  });
});
