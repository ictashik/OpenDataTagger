/** Every `features/<name>/inspector-panel.tsx`, under the selected cell. */
import type { ComponentType } from "react";
import type { InspectorPanelProps } from "./features";

const panels = Object.entries(
  import.meta.glob<ComponentType<InspectorPanelProps>>("../features/*/inspector-panel.tsx", {
    eager: true,
    import: "default",
  }),
);

export function InspectorPanels(props: InspectorPanelProps) {
  return panels.map(([path, Panel]) => <Panel key={`${path}-${props.cell.id}`} {...props} />);
}
