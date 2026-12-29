/*
 * The dense table of the mock-up. `DataTable` covers ordinary lists; the run
 * grid virtualises and builds its own rows from the same parts.
 */
import { useState, type ComponentProps, type ReactNode } from "react";
import { cn } from "@/lib/cn";

export function Table({ className, ...props }: ComponentProps<"table">) {
  return (
    <div className="max-w-full overflow-auto">
      <table className={cn("w-full border-collapse text-left text-xs", className)} {...props} />
    </div>
  );
}

export function THead(props: ComponentProps<"thead">) {
  return <thead {...props} />;
}

export function TBody(props: ComponentProps<"tbody">) {
  return <tbody {...props} />;
}

export function Tr({ className, ...props }: ComponentProps<"tr">) {
  return <tr className={cn("border-b border-line", className)} {...props} />;
}

type Align = { numeric?: boolean };

export function Th({ className, numeric, ...props }: ComponentProps<"th"> & Align) {
  return (
    <th
      scope="col"
      className={cn(
        "whitespace-nowrap border-r border-line bg-panel px-2 py-1 text-[11px] font-medium text-muted last:border-r-0",
        numeric && "text-right",
        className,
      )}
      {...props}
    />
  );
}

export function Td({ className, numeric, ...props }: ComponentProps<"td"> & Align) {
  return (
    <td
      className={cn(
        "border-r border-line px-2 py-1 align-top last:border-r-0",
        numeric && "text-right",
        className,
      )}
      {...props}
    />
  );
}

export interface Column<Row> {
  id: string;
  header: ReactNode;
  cell: (row: Row) => ReactNode;
  numeric?: boolean;
  /** Makes the column sortable by this; null and undefined go last either way. */
  sortValue?: (row: Row) => string | number | null | undefined;
}

interface Sort {
  id: string;
  descending: boolean;
}

/** Ascending, then descending, then back to the order the rows came in. */
function nextSort(sort: Sort | null, id: string): Sort | null {
  if (sort?.id !== id) return { id, descending: false };
  return sort.descending ? null : { id, descending: true };
}

function sorted<Row>(rows: Row[], columns: Column<Row>[], sort: Sort | null): Row[] {
  const value = columns.find((column) => column.id === sort?.id)?.sortValue;
  if (!sort || !value) return rows;
  const way = sort.descending ? -1 : 1;
  return [...rows].sort((a, b) => {
    const [x, y] = [value(a), value(b)];
    if (x === null || x === undefined) return y === null || y === undefined ? 0 : 1;
    if (y === null || y === undefined) return -1;
    if (typeof x === "number" && typeof y === "number") return way * (x - y);
    return way * String(x).localeCompare(String(y), undefined, { numeric: true });
  });
}

export function DataTable<Row>({
  label,
  columns,
  rows,
  rowKey,
  empty,
}: {
  /** Accessible name of the table. */
  label: string;
  columns: Column<Row>[];
  rows: Row[];
  rowKey: (row: Row) => string | number;
  /** Shown instead of the table when there are no rows. */
  empty?: ReactNode;
}) {
  const [sort, setSort] = useState<Sort | null>(null);
  if (rows.length === 0 && empty) return empty;
  return (
    <Table aria-label={label}>
      <THead>
        <Tr>
          {columns.map((column) => {
            const active = sort?.id === column.id ? sort : null;
            return (
              <Th
                key={column.id}
                numeric={column.numeric}
                aria-sort={active ? (active.descending ? "descending" : "ascending") : undefined}
              >
                {column.sortValue ? (
                  <button
                    type="button"
                    onClick={() => setSort(nextSort(sort, column.id))}
                    className="rounded font-medium hover:text-ink"
                  >
                    {column.header}
                    {/* Always there, so the column does not change width. */}
                    <span aria-hidden className="inline-block w-3 text-center">
                      {active ? (active.descending ? "↓" : "↑") : ""}
                    </span>
                  </button>
                ) : (
                  column.header
                )}
              </Th>
            );
          })}
        </Tr>
      </THead>
      <TBody>
        {sorted(rows, columns, sort).map((row) => (
          <Tr key={rowKey(row)}>
            {columns.map((column) => (
              <Td key={column.id} numeric={column.numeric}>
                {column.cell(row)}
              </Td>
            ))}
          </Tr>
        ))}
      </TBody>
    </Table>
  );
}
