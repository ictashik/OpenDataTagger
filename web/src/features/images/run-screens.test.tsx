/** Image cells on the run screen and in the review queue. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { cell, fakeRun } from "@/features/run/test/fakeRun";
import { renderApp } from "@/test/renderApp";
import { fileOf, image, imageCell } from "./testing";

const slow = { timeout: 5000 };
const pictures = [image("one"), image("two")];

const imageCellOf = (row: number) => {
  const file = fileOf("one");
  return cell(row, 0, { value: file, effective_value: file, explanation: null });
};

/** The fake run with its first column making pictures. */
function fakeImageRun(rows = 1) {
  const cells = Array.from({ length: rows }, (_, row) => [imageCellOf(row), cell(row, 1)]).flat();
  const server = fakeRun({ rows, cells });
  const rest = globalThis.fetch;
  const json = async (path: string) =>
    (await rest(new Request(`http://localhost${path}`))).json();

  vi.stubGlobal("fetch", async (request: Request) => {
    const url = new URL(request.url);
    if (url.pathname === "/api/runs/r1/columns") {
      const columns = await json(url.pathname);
      columns.outputs[0].spec.type = "text";
      columns.outputs[0].spec.extra = { image: { model: "fake/pictures" } };
      return Response.json(columns);
    }
    if (url.pathname === "/api/images") {
      const id = Number(url.searchParams.get("cell_id"));
      const held = await json(`/api/cells/${id}`);
      const shown = pictures.find((p) => p.file === held.effective_value)?.id ?? null;
      const item = imageCell(id, { images: pictures, shown, review: held.review });
      return Response.json({ total: 1, offset: 0, counts: {}, items: [item] });
    }
    if (url.pathname === "/api/runs/r1/counts")
      return Response.json({
        columns: [
          {
            column_id: "col-0",
            name: "is_fruit",
            answered: 1,
            distinct_values: 1,
            values: [{ value: fileOf("one"), count: 1 }],
            failed: 0,
            blocked: 0,
            pending: 0,
            cancelled: 0,
            rejected: 0,
          },
        ],
      });
    return rest(request);
  });
  return server;
}

async function openRun() {
  const server = fakeImageRun();
  const user = userEvent.setup();
  renderApp("/runs/r1");
  const grid = await screen.findByRole("grid", { name: "Run rows" }, slow);
  await within(grid).findByRole("columnheader", { name: /is_fruit/ }, slow);
  const panel = screen.getByRole("group", { name: "Selected cell" });
  return { server, user, grid, panel };
}

const posted = (server: ReturnType<typeof fakeRun>) =>
  server.posts().map((p) => [p.path, p.body]);

describe("an image column on the run screen", () => {
  it("shows the picture in the grid, never its file name", async () => {
    const { grid } = await openRun();
    await waitFor(
      () =>
        expect(grid.querySelector("img")).toHaveAttribute("src", "/api/images/one/file"),
      slow,
    );
    expect(grid).not.toHaveTextContent("files/");
  });

  it("shows the picture and how it was made, and offers no typed edit", async () => {
    const { user, panel } = await openRun();
    await user.keyboard("j");
    expect(
      await within(panel).findByRole("img", { name: "Picture of row 1, is_fruit" }, slow),
    ).toHaveAttribute("src", "/api/images/one/file");
    const details = await screen.findByRole("region", { name: "Picture details" }, slow);
    expect(details).toHaveTextContent("seed41");
    expect(details).toHaveTextContent("512 × 768");
    expect(within(details).getByRole("link", { name: /gallery/ })).toHaveAttribute(
      "href",
      "/projects/p1/gallery?run=r1",
    );
    expect(within(panel).queryByRole("button", { name: /^Edit/ })).not.toBeInTheDocument();
    expect(panel).not.toHaveTextContent("tokens");
    expect(panel).not.toHaveTextContent("answer schema");
  });

  it("chooses another candidate, after which approving cannot undo it (§5)", async () => {
    const { server, user, panel } = await openRun();
    await user.keyboard("j");
    const group = await within(panel).findByRole("group", { name: "Pictures of this cell" }, slow);
    expect(within(group).getByRole("button", { name: "Picture 1, in use" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await user.click(within(group).getByRole("button", { name: "Use picture 2" }));
    expect(await within(panel).findByText("A person chose this picture.", {}, slow)).toBeVisible();
    expect(within(panel).queryByRole("button", { name: /Accept/ })).not.toBeInTheDocument();
    await user.keyboard("a");
    await waitFor(
      () =>
        expect(
          within(panel).getByRole("img", { name: "Picture of row 1, is_fruit" }),
        ).toHaveAttribute("src", "/api/images/two/file"),
      slow,
    );
    expect(posted(server)).toEqual([
      ["/api/cells/1/review", { action: "edit", value: fileOf("two") }],
    ]);
  });

  it("accepts an unreviewed picture with A", async () => {
    const { server, user, panel } = await openRun();
    await user.keyboard("j");
    await within(panel).findByRole("button", { name: /Accept/ });
    await user.keyboard("a");
    expect(await within(panel).findByText("Accepted by a person.")).toBeVisible();
    expect(posted(server)).toEqual([["/api/cells/1/review", { action: "accept" }]]);
  });

  it("counts pictures without listing their files", async () => {
    const { user } = await openRun();
    await user.click(screen.getByRole("button", { name: /Counts per answer/ }));
    const counted = await screen.findByRole("listitem", { name: "is_fruit" }, slow);
    expect(counted).toHaveTextContent("1 pictures.");
    expect(counted).not.toHaveTextContent("files/");
    expect(within(counted).getByRole("link", { name: /gallery/ })).toBeInTheDocument();
  });
});

describe("an image cell in the review queue", () => {
  it("is shown as a picture", async () => {
    fakeImageRun();
    renderApp("/projects/p1/review?show=all");
    const queue = await screen.findByRole("list", { name: "Queue" }, slow);
    const current = screen.getByRole("region", { name: "Current answer" });
    expect(
      await within(current).findByRole("img", { name: /Picture of row 1/ }, slow),
    ).toBeInTheDocument();
    await waitFor(() => expect(queue).toHaveTextContent("picture"), slow);
    expect(queue).not.toHaveTextContent("files/");
  });
});
