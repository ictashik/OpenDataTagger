/**
 * The columns whose replies were cut off at the token limit, and the way out.
 * A run keeps the settings it started with, so a retry sends the same request.
 */
import type { ReactNode } from "react";
import type { components } from "@/api/client";
import { cn } from "@/lib/cn";
import { formatCount } from "@/lib/format";

export type CutOffColumn = components["schemas"]["CutOffColumn"];

export function CutOffNotice({
  columns,
  className,
  children,
}: {
  columns: readonly CutOffColumn[];
  className?: string;
  children?: ReactNode;
}) {
  if (columns.length === 0) return null;
  const found = columns
    .map(({ column, cells }) => `${formatCount(cells)} ${cells === 1 ? "cell" : "cells"} of ${column}`)
    .join(", ");
  return (
    <p role="status" className={cn("break-words text-attention", className)}>
      ! Cut off at the token limit: {found}. Raise max_tokens or lower thinking on the column, then
      start a new run. {children}
    </p>
  );
}
