/** Every `features/<name>/column-panel.tsx`, under the column editor. */
import type { ComponentType } from "react";
import type { ColumnPanelProps } from "./features";

const panels = Object.entries(
  import.meta.glob<ComponentType<ColumnPanelProps>>("../features/*/column-panel.tsx", {
    eager: true,
    import: "default",
  }),
);

export function ColumnPanels(props: ColumnPanelProps) {
  return panels.map(([path, Panel]) => <Panel key={path} {...props} />);
}
