import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp } from "@/test/renderApp";
import { fakeTrust, type Options } from "./fakeTrust";

const slow = { timeout: 5000 };

async function open(options?: Options, path = "/projects/p1/gold") {
  const server = fakeTrust(options);
  const user = userEvent.setup();
  const app = renderApp(path);
  return { ...app, server, user };
}

const row = (number: number) => screen.findByRole("region", { name: `Row ${number}` }, slow);

describe("gold labelling", () => {
  it("is in the rail of a project", async () => {
    await open();
    const rail = await screen.findByRole("navigation", { name: "Main" }, slow);
    await waitFor(() => expect(within(rail).getByRole("link", { name: "Gold" })).toBeVisible());
    expect(within(rail).getByRole("link", { name: "Arena" })).toHaveAttribute(
      "href",
      "/projects/p1/arena",
    );
  });

  it("shows the row and the question, and answers with one key", async () => {
    const { server, user } = await open();
    const first = await row(1);
    expect(first).toHaveTextContent("item 1");
    expect(first).toHaveTextContent("note 1");
    expect(first).toHaveTextContent("Keep this?");
    await user.keyboard("y");
    await row(2);
    await user.keyboard("2");
    await row(3);
    expect(server.labelPosts()).toEqual([
      { column_id: "c1", labels: [{ row: 0, value: "yes" }], dataset_id: "d1" },
      { column_id: "c1", labels: [{ row: 1, value: "no" }], dataset_id: "d1" },
    ]);
    expect(await screen.findByText(/of 8 rows labelled/)).toHaveTextContent("2 of 8");
  });

  it("answers a list by number", async () => {
    const { server, user } = await open({
      spec: { type: "category", options: ["low", "middle", "high"] },
    });
    await row(1);
    await user.keyboard("3");
    await row(2);
    expect(server.labelPosts()[0]).toMatchObject({ labels: [{ row: 0, value: "high" }] });
  });

  it("types a number, keeps the row and says why when it is refused", async () => {
    const { server, user } = await open({ spec: { type: "number" } });
    await row(1);
    const box = screen.getByRole("textbox", { name: "Your answer" });
    expect(box).toHaveFocus();
    await user.type(box, "many{Enter}");
    expect(await screen.findByText(/Not saved: not valid number/)).toBeVisible();
    await row(1);
    await user.clear(box);
    await user.type(box, "12{Enter}");
    await row(2);
    expect(server.gold.get(0)?.value).toBe("12");
  });

  it("skips and steps back without labelling, and changes an earlier label", async () => {
    const { server, user } = await open();
    await row(1);
    await user.keyboard("y");
    await row(2);
    await user.keyboard("j");
    await row(3);
    expect(server.labelPosts()).toHaveLength(1);
    await user.keyboard("kk");
    const first = await row(1);
    expect(within(first).getByRole("button", { name: /Yes/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await user.keyboard("n");
    await waitFor(() => expect(server.gold.get(0)?.value).toBe("no"), slow);
    await row(2);
    await user.click(screen.getByRole("button", { name: /Back/ }));
    await user.click(await screen.findByRole("button", { name: "Remove label" }));
    await waitFor(() => expect(server.gold.has(0)).toBe(false), slow);
  });

  it("never shows an agent's answer while labelling", async () => {
    const { server, user } = await open({ labels: [{ row: 4, value: "yes", source: "agent" }] });
    await row(1);
    const list = screen.getByRole("region", { name: "Labelled rows" });
    expect(list).toHaveTextContent("labelled by an agent");
    expect(list).not.toHaveTextContent("yes");
    await user.click(within(list).getByRole("button", { name: /row 5/ }));
    const theirs = await row(5);
    expect(theirs).toHaveTextContent("Its answer is hidden");
    for (const button of within(theirs).getAllByRole("button", { name: /Yes|No/ }))
      expect(button).toHaveAttribute("aria-pressed", "false");
    await user.keyboard("n");
    await waitFor(
      () => expect(server.gold.get(4)).toMatchObject({ value: "no", source: "human" }),
      slow,
    );
  });

  it("labels nothing while the row cannot be shown", async () => {
    const server = fakeTrust();
    const answer = window.fetch;
    // The queue answers, the counts fail: an error stands where the row would.
    window.fetch = (input) => {
      const { method, url } = input as Request;
      return method === "GET" && new URL(url).pathname === "/api/projects/p1/gold"
        ? Promise.resolve(Response.json({ detail: "database is busy" }, { status: 400 }))
        : answer(input);
    };
    const user = userEvent.setup();
    renderApp("/projects/p1/gold");
    expect(await screen.findByText("database is busy", undefined, slow)).toBeVisible();
    await waitFor(() =>
      expect(server.calls.some((c) => c.path.endsWith("/gold/queue"))).toBe(true),
    );
    await new Promise((resolve) => setTimeout(resolve, 100)); // its rows arrive
    await user.keyboard("y");
    expect(server.labelPosts()).toEqual([]);
  });

  it("imports from a run's reviews, and says why a data column is refused", async () => {
    const { server, user } = await open();
    await row(1);
    await user.click(screen.getByRole("button", { name: "Import labels…" }));
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByRole("combobox", { name: "Run" }, slow);
    await user.click(within(dialog).getByRole("button", { name: "Import" }));
    expect(await within(dialog).findByText(/3 labels stored/)).toBeVisible();
    await user.click(within(dialog).getByRole("radio", { name: /A column of the data/ }));
    await user.selectOptions(
      within(dialog).getByRole("combobox", { name: "Data column" }),
      "notes",
    );
    await user.click(within(dialog).getByRole("button", { name: "Import" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("is shown 'notes'");
    expect(server.labelPosts()).toEqual([
      { column_id: "c1", from_run: "r1" },
      { column_id: "c1", from_column: "notes" },
    ]);
  });

  it("adds a section to the column editor", async () => {
    await open({ labels: [{ row: 0, value: "yes", source: "human" }] }, "/projects/p1/columns");
    await waitFor(
      () =>
        expect(screen.getByRole("region", { name: "Accuracy" })).toHaveTextContent(
          "1 row labelled by you.",
        ),
      slow,
    );
    const panel = screen.getByRole("region", { name: "Accuracy" });
    expect(within(panel).getByRole("link", { name: "Label rows" })).toHaveAttribute(
      "href",
      "/projects/p1/gold?column=c1",
    );
  });
});
