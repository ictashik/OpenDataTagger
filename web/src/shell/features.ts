/**
 * What a feature folder can add without anyone editing the shell:
 *
 *   features/<name>/route.tsx            default export: a `Feature` (screens, rail links)
 *   features/<name>/column-panel.tsx     default export: a section of the column editor
 *   features/<name>/inspector-panel.tsx  default export: a section of the run inspector
 *
 * The panels are picked up by ./ColumnPanels.tsx and ./InspectorPanels.tsx.
 */
import type { ReactNode } from "react";
import type { components } from "@/api/client";

export interface FeatureRoute {
  path: string;
  title: string;
  /** The computer screen; load it with `lazy`, this module is in the first download. */
  element: ReactNode;
  /** What a phone gets instead; by default "open on a computer". */
  phone?: ReactNode;
}

export type RailEntry = {
  label: string;
  /** Lower comes first; after the shell's own links. */
  order?: number;
} & ({ /** `/projects/:projectId/<project>` */ project: string } | { to: string });

export interface Feature {
  routes: FeatureRoute[];
  rail?: RailEntry[];
}

export interface ColumnPanelProps {
  projectId: string;
  /** A saved column; a new one has no panels. */
  column: components["schemas"]["ColumnOut"];
}

export interface InspectorPanelProps {
  projectId: string;
  runId: string;
  columnName: string;
  cell: components["schemas"]["CellView"];
}

const modules = import.meta.glob<Feature>("../features/*/route.tsx", {
  eager: true,
  import: "default",
});

export const featureRoutes: FeatureRoute[] = Object.values(modules).flatMap((f) => f.routes);

export const featureRail: RailEntry[] = Object.values(modules)
  .flatMap((f) => f.rail ?? [])
  .sort((a, b) => (a.order ?? 100) - (b.order ?? 100) || a.label.localeCompare(b.label));
