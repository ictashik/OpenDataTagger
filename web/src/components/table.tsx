/*
 * The dense table of the mock-up. `DataTable` covers ordinary lists; the run
 * grid virtualises and builds its own rows from the same parts.
 */
import type { ComponentProps, ReactNode } from "react";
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
  if (rows.length === 0 && empty) return empty;
  return (
    <Table aria-label={label}>
      <THead>
        <Tr>
          {columns.map((column) => (
            <Th key={column.id} numeric={column.numeric}>
              {column.header}
            </Th>
          ))}
        </Tr>
      </THead>
      <TBody>
        {rows.map((row) => (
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
