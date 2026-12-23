/** The two kinds of node: the data's columns, and one output column. */
import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";
import { Link } from "react-router";
import { TYPES } from "@/features/columns/form";
import { cn } from "@/lib/cn";
import { conditionText, type Graph, type GraphColumn } from "./wires";

export type DataNode = Node<{ graph: Graph }, "data">;
export type ColumnNode = Node<{ column: GraphColumn; graph: Graph; projectId: string }, "column">;
export type GraphNode = DataNode | ColumnNode;

export const DATA_ID = "data";

function DataNodeView({ data }: NodeProps<DataNode>) {
  const { inputs, default_inputs } = data.graph;
  return (
    <div className="w-[200px] rounded-md border border-line bg-panel">
      <p className="border-b border-line px-3 py-1.5 font-sans font-semibold">Data</p>
      {inputs.length === 0 && <p className="px-3 py-1.5 text-muted">No data yet</p>}
      <ul className="py-1">
        {inputs.map((name, index) => (
          <li key={name} className="relative px-3 py-0.5" title={name}>
            <span className="block truncate">{name}</span>
            {!default_inputs.includes(name) && (
              <span className="block text-[10px] text-muted">not sent by default</span>
            )}
            <Handle
              type="source"
              position={Position.Right}
              id={`in-${index}`}
              aria-label={`Wire from ${name}`}
            />
          </li>
        ))}
      </ul>
    </div>
  );
}

function contextText(column: GraphColumn): string {
  const chosen = column.context_setting?.filter((name) => column.context.includes(name));
  if (column.context_setting?.length === 0) return "nothing";
  // A list that matches nothing falls back to the default (§7).
  return chosen?.length ? `${chosen.length} chosen` : `default (${column.context.length})`;
}

/** Why a condition wire carries no value, if it does not. */
function conditionProblem(graph: Graph, column: GraphColumn): string | null {
  const field = column.condition?.field;
  if (!field) return null;
  const index = graph.columns.findIndex((c) => c.id === column.id);
  if (graph.inputs.includes(field) || graph.columns.slice(0, index).some((c) => c.name === field)) {
    return null;
  }
  return graph.columns.some((c) => c.name === field)
    ? `${field} comes later: no value yet`
    : `${field} is not a column`;
}

function ColumnNodeView({ data, selected }: NodeProps<ColumnNode>) {
  const { column, graph, projectId } = data;
  const type = column.image ? "Image" : TYPES.find((t) => t.value === column.type)?.label;
  const problem = conditionProblem(graph, column);
  return (
    <div
      className={cn(
        "w-[240px] cursor-pointer rounded-md border bg-panel",
        selected ? "border-accent" : "border-line",
      )}
    >
      <div className="relative border-b border-line px-3 py-1.5">
        <p className="truncate font-sans font-semibold" title={column.name}>
          {column.name}
        </p>
        <p className="text-[11px] text-muted">
          {type} · version {column.version}
        </p>
        <Handle
          type="source"
          position={Position.Right}
          id="out"
          aria-label={`Wire from ${column.name}`}
        />
      </div>
      <dl className="py-1 text-[11px]">
        <div className="relative flex gap-1.5 px-3 py-0.5">
          <Handle
            type="target"
            position={Position.Left}
            id="context"
            aria-label={`Context of ${column.name}`}
          />
          <dt className="text-muted">context</dt>
          <dd className="truncate">{contextText(column)}</dd>
        </div>
        <div className="relative flex gap-1.5 px-3 py-0.5">
          <Handle
            type="target"
            position={Position.Left}
            id="condition"
            aria-label={`Condition of ${column.name}`}
          />
          <dt className="text-muted">condition</dt>
          <dd className="min-w-0 break-words">
            {column.condition ? `only when ${conditionText(column.condition)}` : "none"}
            {problem && <span className="block text-attention">{problem}</span>}
          </dd>
        </div>
      </dl>
      <p className="border-t border-line px-3 py-1 text-right text-[11px]">
        <Link
          to={`/projects/${projectId}/columns?column=${column.id}`}
          aria-label={`Edit ${column.name}`}
          className="nodrag nopan underline"
        >
          Edit
        </Link>
      </p>
    </div>
  );
}

export const nodeTypes = { data: DataNodeView, column: ColumnNodeView };
