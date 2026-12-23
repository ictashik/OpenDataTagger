/**
 * The pictures of one project, or of every project (DESIGN §22): filters, a
 * selection to retry or zip, a lightbox with the candidates, and every action
 * on the keyboard. The URL says what is shown.
 */
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router";
import { api, unwrap } from "@/api/client";
import { Page } from "@/components/page";
import { useKeyHints, useShellProject } from "@/components/shell-slots";
import { EmptyState, InlineError, QueryState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Checkbox, Select } from "@/components/ui/input";
import type { GalleryCell, GalleryImage } from "@/features/images/data";
import { useCommands, type Command } from "@/features/palette/registry";
import { keys } from "@/features/projects/data";
import { isShortcut } from "@/features/run/grid/keyGuard";
import { useKeydown } from "@/features/run/inspector/useKeydown";
import { cn } from "@/lib/cn";
import { formatCount } from "@/lib/format";
import { Card } from "./Card";
import {
  failedCells,
  FILTERS,
  PAGE_SIZE,
  useGallery,
  useGalleryActions,
  type Filter,
  type Scope,
} from "./data";
import { Lightbox } from "./Lightbox";
import { approvalOf, canReject, canRerun, faceOf } from "./state";

const HINTS = [
  { keys: "J K H L", label: "move" },
  { keys: "Space", label: "select" },
  { keys: "↵", label: "open" },
  { keys: "A", label: "approve" },
  { keys: "X", label: "reject" },
  { keys: "R", label: "retry" },
  { keys: "S", label: "same seed" },
  { keys: "/", label: "filter" },
];

/** As the run screen's keys, and a ticked box, where a click leaves the focus. */
function isGalleryKey(event: KeyboardEvent): boolean {
  if (isShortcut(event)) return true;
  if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return false;
  const target = event.target;
  if (!(target instanceof HTMLInputElement) || target.type !== "checkbox") return false;
  return document.querySelector("[role='dialog'], [role='alertdialog']") === null;
}

interface Retry {
  cellIds: number[];
  sameSeed: boolean;
  /** How many of them a person reviewed. */
  reviewed: number;
}

function GalleryView({
  scope,
  filter,
  page,
  onFilter,
  onPage,
  showProject,
}: {
  scope: Scope;
  filter: Filter;
  page: number;
  onFilter: (filter: Filter) => void;
  onPage: (page: number) => void;
  showProject: boolean;
}) {
  useKeyHints(HINTS);
  const gallery = useGallery(scope, filter, page);
  const actions = useGalleryActions();
  const data = gallery.data;
  const items = data?.items ?? [];

  // The current card is remembered by cell, and by place for when it leaves.
  const [current, setCurrent] = useState<{ id: number | null; index: number }>({
    id: null,
    index: 0,
  });
  const found = items.findIndex((item) => item.cell_id === current.id);
  const at = found >= 0 ? found : Math.max(0, Math.min(current.index, items.length - 1));
  const item: GalleryCell | undefined = items[at];
  const active = current.id !== null ? item : undefined;

  /** cell id → whether a person reviewed it, which a retry would remove. */
  const [selected, setSelected] = useState<ReadonlyMap<number, boolean>>(new Map());
  const [open, setOpen] = useState(false);
  const [asking, setAsking] = useState<Retry | null>(null);
  const [notice, setNotice] = useState("");
  const [gathering, setGathering] = useState<{ error: unknown } | "busy" | null>(null);

  // A selection belongs to what is shown: another scope or filter drops it.
  const shown = `${scope.projectId ?? ""} ${scope.runId ?? ""} ${filter}`;
  const [seen, setSeen] = useState(shown);
  if (seen !== shown) {
    setSeen(shown);
    setSelected(new Map());
    setCurrent({ id: null, index: 0 });
    setNotice("");
    setGathering(null);
  }
  // The last picture left the page while it was open large.
  if (open && data && data.items.length === 0) setOpen(false);

  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  // A page emptied by reviews or retries gives way to the last one that is left.
  useEffect(() => {
    if (data && data.items.length === 0 && page > 0 && data.offset === page * PAGE_SIZE)
      onPage(pages - 1);
  }, [data, page, pages, onPage]);

  const grid = useRef<HTMLUListElement>(null);
  const cards = () => [...(grid.current?.querySelectorAll<HTMLElement>("[data-card]") ?? [])];
  const focusCard = (index: number) => cards()[index]?.focus();
  const filterButton = useRef<HTMLButtonElement>(null);

  // A card that leaves the page takes the focus with it: give it to the one now there.
  const inGrid = useRef(false);
  useEffect(() => {
    if (inGrid.current && document.activeElement === document.body && !open && !asking)
      focusCard(at);
    // Only when the list changed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  // --- actions -------------------------------------------------------------------
  const busy = actions.review.isPending || actions.rerun.isPending;
  const approve = (cell: GalleryCell, image: GalleryImage | undefined) => {
    const sent = approvalOf(cell, image);
    if (sent && !busy) actions.review.mutate({ cellId: cell.cell_id, ...sent });
  };
  const reject = (cell: GalleryCell) => {
    if (canReject(cell) && !busy) actions.review.mutate({ cellId: cell.cell_id, action: "reject" });
  };
  const send = (cellIds: number[], sameSeed: boolean) => {
    setAsking(null);
    setNotice("");
    actions.rerun.mutate(
      { cellIds, sameSeed },
      {
        onSuccess: ({ rerun, refused }) => {
          const parts = [
            `${formatCount(rerun.length)} ${rerun.length === 1 ? "cell" : "cells"} queued` +
              (sameSeed ? " with the same seed." : "."),
          ];
          if (refused.length > 0)
            parts.push(`${formatCount(refused.length)} not retried: ${refused[0].detail}`);
          setNotice(parts.join(" "));
          if (cellIds.length > 1) setSelected(new Map());
        },
      },
    );
  };
  /** A re-run removes a person's review, so that is asked first (as in the run). */
  const retry = (cellIds: number[], sameSeed: boolean, reviewed: number) => {
    if (busy || cellIds.length === 0) return;
    if (reviewed > 0) setAsking({ cellIds, sameSeed, reviewed });
    else send(cellIds, sameSeed);
  };
  const retryOne = (cell: GalleryCell, sameSeed: boolean) => {
    if (canRerun(cell) && (!sameSeed || cell.images.length > 0))
      retry([cell.cell_id], sameSeed, cell.review ? 1 : 0);
  };
  const retrySelected = (sameSeed: boolean) =>
    retry([...selected.keys()], sameSeed, [...selected.values()].filter(Boolean).length);
  const retryFailed = async () => {
    setGathering("busy");
    try {
      const ids = await failedCells(scope);
      setGathering(null);
      // A failed cell has no review to lose: one with a chosen picture is not "failed".
      retry(ids, false, 0);
    } catch (error) {
      setGathering({ error });
    }
  };
  const zipSelected = () => actions.zip.mutate({ cell_ids: [...selected.keys()] });

  const toggle = (cell: GalleryCell) =>
    setSelected((held) => {
      const next = new Map(held);
      if (!next.delete(cell.cell_id)) next.set(cell.cell_id, cell.review !== null);
      return next;
    });
  const allOnPage = items.length > 0 && items.every((i) => selected.has(i.cell_id));
  const togglePage = () =>
    setSelected((held) => {
      const next = new Map(held);
      for (const i of items) {
        if (allOnPage) next.delete(i.cell_id);
        else next.set(i.cell_id, i.review !== null);
      }
      return next;
    });

  const step = (to: number) => {
    const index = Math.max(0, Math.min(items.length - 1, to));
    if (!items[index]) return;
    setCurrent({ id: items[index].cell_id, index });
    if (!open) focusCard(index);
  };
  /** Cards in the first line of the grid; 1 where there is no layout. */
  const perRow = () => {
    const all = cards();
    if (!all.length || !all[0].offsetHeight) return 1;
    return all.filter((card) => card.offsetTop === all[0].offsetTop).length;
  };

  // --- keys ------------------------------------------------------------------------
  useKeydown((event) => {
    if (!isGalleryKey(event)) return;
    const within = grid.current?.contains(event.target as Node) ?? false;
    const onCard = (event.target as Element).hasAttribute?.("data-card") ?? false;
    const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    const move = (by: number) => step(current.id === null ? 0 : at + by);
    if (key === "j" || (within && key === "ArrowDown")) move(perRow());
    else if (key === "k" || (within && key === "ArrowUp")) move(-perRow());
    else if (key === "l" || (within && key === "ArrowRight")) move(1);
    else if (key === "h" || (within && key === "ArrowLeft")) move(-1);
    else if (key === "/") filterButton.current?.focus();
    else if (key === "Escape" && selected.size > 0) setSelected(new Map());
    else if (!active || event.repeat) return;
    else if (key === "a") approve(active, faceOf(active));
    else if (key === "x") reject(active);
    else if (key === "r") retryOne(active, false);
    else if (key === "s") retryOne(active, true);
    else if (key === " " && onCard) toggle(active);
    else if (key === "Enter" && onCard) setOpen(true);
    else return;
    event.preventDefault();
  });

  const commands: Command[] = [];
  if (active) {
    const group = `Row ${active.row_idx + 1} · ${active.column}`;
    if (approvalOf(active, faceOf(active)))
      commands.push({
        id: "approve",
        group,
        label: "Approve picture",
        keys: "A",
        run: () => approve(active, faceOf(active)),
      });
    if (canReject(active))
      commands.push({
        id: "reject",
        group,
        label: "Reject picture",
        keys: "X",
        run: () => reject(active),
      });
    if (canRerun(active))
      commands.push({
        id: "retry",
        group,
        label: "Retry cell",
        keys: "R",
        run: () => retryOne(active, false),
      });
  }
  if (selected.size > 0) {
    commands.push(
      { id: "retry-selected", group: "Selection", label: "Retry selected", run: () => retrySelected(false) },
      {
        id: "retry-selected-seed",
        group: "Selection",
        label: "Retry selected with the same seed",
        run: () => retrySelected(true),
      },
      { id: "zip-selected", group: "Selection", label: "Zip selected", run: zipSelected },
    );
  }
  commands.push(
    ...FILTERS.map(({ id, label }) => ({
      id: `gallery-${id}`,
      group: "Filter",
      label: `Show ${label.toLowerCase()} pictures`,
      run: () => onFilter(id),
    })),
  );
  useCommands(commands);

  const failure = actions.review.error ?? actions.rerun.error ?? actions.zip.error;
  const count = selected.size;

  return (
    <>
      <div role="group" aria-label="Show" className="flex flex-wrap gap-1">
        {FILTERS.map(({ id, label }) => (
          <button
            key={id}
            type="button"
            ref={filter === id ? filterButton : undefined}
            aria-pressed={filter === id}
            onClick={() => onFilter(id)}
            className={cn(
              "rounded-md border px-2 py-0.5 text-[11px]",
              filter === id ? "border-accent text-ink" : "border-line text-muted hover:text-ink",
            )}
          >
            {label}
            {data && (
              <span
                className={cn("ml-1 tabular-nums", id === "failed" && data.counts.failed && "text-failed")}
              >
                {formatCount(data.counts[id])}
              </span>
            )}
          </button>
        ))}
      </div>

      <div role="group" aria-label="Selection" className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-1.5">
          <Checkbox checked={allOnPage} onChange={togglePage} disabled={items.length === 0} />
          Select all on this page
        </label>
        <span role="status" className="text-muted tabular-nums">
          {formatCount(count)} selected
        </span>
        <Button size="sm" disabled={count === 0 || busy} onClick={() => retrySelected(false)}>
          Retry selected
        </Button>
        <Button size="sm" disabled={count === 0 || busy} onClick={() => retrySelected(true)}>
          Retry with the same seed
        </Button>
        <Button size="sm" disabled={count === 0 || actions.zip.isPending} onClick={zipSelected}>
          Zip selected
        </Button>
        {count > 0 && (
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Map())}>
            Clear selection
          </Button>
        )}
        {!!data?.counts.failed && (
          <Button
            size="sm"
            className="ml-auto"
            disabled={busy || gathering === "busy"}
            onClick={() => void retryFailed()}
          >
            Retry all failed ({formatCount(data.counts.failed)})
          </Button>
        )}
      </div>

      {notice && (
        <p role="status" className="break-words">
          {notice}
        </p>
      )}
      {!open && <InlineError error={failure} />}
      {gathering && gathering !== "busy" && <InlineError error={gathering.error} />}

      <QueryState
        query={gallery}
        isEmpty={(found) => found.items.length === 0}
        empty={
          <EmptyState title={FILTERS.find((f) => f.id === filter)!.none}>
            {filter === "all"
              ? "Make a column an image column (Columns, then Images), then start a run."
              : undefined}
          </EmptyState>
        }
      >
        {() => (
          // The focus is followed to give it back when a card leaves (above).
          <ul
            ref={grid}
            aria-label="Pictures"
            className="grid grid-cols-[repeat(auto-fill,minmax(200px,1fr))] gap-2"
            onFocus={() => (inGrid.current = true)}
            onBlur={(event) => {
              const to = event.relatedTarget;
              if (to instanceof Node && !event.currentTarget.contains(to)) inGrid.current = false;
            }}
          >
            {items.map((cell, index) => (
              <Card
                key={cell.cell_id}
                item={cell}
                showProject={showProject}
                tabbable={index === at}
                current={current.id !== null && index === at}
                selected={selected.has(cell.cell_id)}
                busy={busy}
                onFocus={() => setCurrent({ id: cell.cell_id, index })}
                onOpen={() => {
                  setCurrent({ id: cell.cell_id, index });
                  setOpen(true);
                }}
                onToggle={() => toggle(cell)}
                onApprove={() => approve(cell, faceOf(cell))}
                onReject={() => reject(cell)}
                onRetry={(sameSeed) => retryOne(cell, sameSeed)}
              />
            ))}
          </ul>
        )}
      </QueryState>

      {total > PAGE_SIZE && (
        <nav aria-label="Pages" className="flex items-center gap-2">
          <Button size="sm" disabled={page === 0} onClick={() => onPage(page - 1)}>
            Previous page
          </Button>
          <span className="text-muted tabular-nums">
            Page {formatCount(page + 1)} of {formatCount(pages)}
          </span>
          <Button size="sm" disabled={page >= pages - 1} onClick={() => onPage(page + 1)}>
            Next page
          </Button>
        </nav>
      )}

      {open && item && (
        <Lightbox
          item={item}
          busy={busy}
          error={failure}
          first={at === 0}
          last={at === items.length - 1}
          onClose={() => setOpen(false)}
          onReturnFocus={() => focusCard(at)}
          onStep={(by) => step(at + by)}
          onApprove={(image) => approve(item, image)}
          onReject={() => reject(item)}
          onRetry={(sameSeed) => retryOne(item, sameSeed)}
        />
      )}

      <Dialog open={asking !== null} onOpenChange={(next) => !next && setAsking(null)}>
        <DialogContent
          title={
            asking && asking.cellIds.length > 1
              ? `Make ${formatCount(asking.cellIds.length)} cells again?`
              : "Make this cell again?"
          }
          description={
            asking && asking.cellIds.length > 1
              ? `${formatCount(asking.reviewed)} of them have a review, which is removed. The pictures already made are kept.`
              : "Its review is removed. The pictures already made are kept."
          }
        >
          <div className="flex justify-end gap-2">
            <Button onClick={() => setAsking(null)}>Keep it</Button>
            <Button
              variant="danger"
              onClick={() => asking && send(asking.cellIds, asking.sameSeed)}
            >
              Retry
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}

export default function GalleryPage() {
  const { projectId: own } = useParams();
  const [params, setParams] = useSearchParams();
  const filter = FILTERS.find((f) => f.id === params.get("filter"))?.id ?? "all";
  const page = Math.max(0, (Math.trunc(Number(params.get("page"))) || 1) - 1);
  const runId = params.get("run") ?? undefined;
  const projectId = own ?? params.get("project") ?? undefined;

  const projects = useQuery({
    queryKey: keys.projects,
    queryFn: () => unwrap(api.GET("/api/projects")),
  });
  const project = projects.data?.find((p) => p.id === projectId);
  useShellProject(own ? { id: own, name: project?.name } : null);
  const runs = useQuery({
    queryKey: keys.runs(own ?? ""),
    enabled: own !== undefined,
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/runs", { params: { path: { project_id: own! } } }),
      ),
  });

  const show = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [name, value] of Object.entries(changes)) {
      if (value === null) next.delete(name);
      else next.set(name, value);
    }
    setParams(next, { replace: true });
  };
  // A filter or a scope starts again at the first page.
  const onFilter = (next: Filter) => show({ filter: next === "all" ? null : next, page: null });
  const onPage = (next: number) => show({ page: next > 0 ? String(next + 1) : null });

  const zipAll = useGalleryActions().zip;

  return (
    <Page
      title={own ? "Gallery" : "All images"}
      actions={
        <>
          {own ? (
            <label className="flex items-center gap-1.5 text-muted">
              Run
              <Select
                value={runId ?? ""}
                onChange={(e) => show({ run: e.target.value || null, page: null })}
                className="w-auto"
              >
                <option value="">All runs</option>
                {runs.data?.map((run) => (
                  <option key={run.id} value={run.id}>
                    {run.number}
                    {run.sample_rows ? ` (sample of ${run.sample_rows})` : ""}
                  </option>
                ))}
              </Select>
            </label>
          ) : (
            <label className="flex items-center gap-1.5 text-muted">
              Project
              <Select
                value={projectId ?? ""}
                onChange={(e) => show({ project: e.target.value || null, page: null })}
                className="w-auto max-w-[20rem]"
              >
                <option value="">All projects</option>
                {projects.data?.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </Select>
            </label>
          )}
          <Button
            disabled={zipAll.isPending}
            onClick={() => zipAll.mutate(projectId ? { project_id: projectId } : {})}
          >
            {zipAll.isPending
              ? "Making the zip…"
              : projectId
                ? "Zip this project"
                : "Zip everything"}
          </Button>
        </>
      }
    >
      <InlineError error={zipAll.error} />
      <GalleryView
        scope={{ projectId, runId }}
        filter={filter}
        page={page}
        onFilter={onFilter}
        onPage={onPage}
        showProject={!projectId}
      />
    </Page>
  );
}
