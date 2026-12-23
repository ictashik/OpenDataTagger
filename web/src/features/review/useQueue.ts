import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { blockOf, CellStore } from "@/features/run/grid/cellStore";
import { useRowIndex } from "@/features/run/grid/live";
import { fetchCells } from "@/features/run/grid/queries";
import { itemsOf, rowFilter, untouched, type Item, type ReviewMode } from "./queue";

/** How many blocks of rows are read before asking whether to go on. */
const BATCH = 20;
/** Items kept ready beyond the one shown. */
const AHEAD = 6;

export function useQueue(runId: string, mode: ReviewMode, position: number) {
  const index = useRowIndex(runId, rowFilter(mode));
  const rows = index.data;
  const blocks = useMemo(() => {
    const grouped = new Map<number, number[]>();
    for (const row of rows ?? []) {
      const block = grouped.get(blockOf(row));
      if (block) block.push(row);
      else grouped.set(blockOf(row), [row]);
    }
    return [...grouped];
  }, [rows]);

  // Nothing is dropped: the queue goes back to what it has shown.
  const store = useMemo(
    () => new CellStore((from, to) => fetchCells(runId, from, to), Infinity),
    [runId],
  );
  useSyncExternalStore(store.subscribe, store.getVersion);

  const [found, setFound] = useState<{ read: number; limit: number; items: Item[] }>({
    read: 0,
    limit: BATCH,
    items: [],
  });
  const { read, limit, items } = found;
  const wanted = read < blocks.length && read < limit && items.length < position + AHEAD;

  useEffect(() => {
    if (!wanted) return;
    let cancelled = false;
    const [block, inBlock] = blocks[read];
    void store.load(block).then(() => {
      if (cancelled || !store.isReady(block)) return;
      setFound((held) => {
        if (held.read !== read) return held;
        // The unreviewed answers end where the work does.
        const beyond = mode === "all" && untouched(store, inBlock);
        return {
          read: read + 1,
          limit: beyond ? read + 1 : held.limit,
          items: [...held.items, ...itemsOf(store, inBlock, mode)],
        };
      });
    });
    return () => {
      cancelled = true;
    };
  }, [wanted, read, blocks, store, mode]);

  const lookFurther = useCallback(
    () => setFound((held) => ({ ...held, limit: held.read + BATCH })),
    [],
  );

  return {
    store,
    items,
    searching: index.data === undefined || wanted,
    more: read < blocks.length,
    lookFurther,
    error: index.error ?? store.error(),
    retry: () => {
      store.retryFailed();
      void index.refetch();
    },
  };
}
