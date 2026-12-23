/** One wire. A selected one carries the button that removes it. */
import {
  BaseEdge,
  EdgeLabelRenderer,
  getBezierPath,
  useReactFlow,
  type Edge,
  type EdgeProps,
} from "@xyflow/react";
import { Button } from "@/components/ui/button";
import type { Wire } from "./wires";

export type WireEdgeType = Edge<{ wire: Wire; label: string }, "wire">;

function WireEdge({ id, data, selected, ...ends }: EdgeProps<WireEdgeType>) {
  const [path, x, y] = getBezierPath(ends);
  const { deleteElements } = useReactFlow();
  return (
    <>
      <BaseEdge id={id} path={path} interactionWidth={16} />
      {selected && (
        <EdgeLabelRenderer>
          <Button
            size="sm"
            variant="danger"
            className="nodrag nopan pointer-events-auto absolute"
            // Above the selected wire, which React Flow raises over everything (1000).
            style={{ transform: `translate(-50%, -50%) translate(${x}px, ${y}px)`, zIndex: 1001 }}
            aria-label={`Remove wire: ${data?.label}`}
            onClick={() => void deleteElements({ edges: [{ id }] })}
          >
            × Remove
          </Button>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

export const edgeTypes = { wire: WireEdge };
