/**
 * The canvas: pan, zoom, drag a node, drag a wire, click a node to edit it.
 * It keeps only what is about looking (selection, hover, sizes); the columns
 * and positions are the server's, passed in.
 */
import "@xyflow/react/dist/base.css";
import "./graph.css";
import {
  Controls,
  ReactFlow,
  type Connection,
  type OnEdgesChange,
  type OnNodesChange,
} from "@xyflow/react";
import { useState, type MouseEvent } from "react";
import { DATA_ID, nodeTypes, type GraphNode } from "./nodes";
import { edgeTypes, type WireEdgeType } from "./WireEdge";
import {
  connect,
  disconnect,
  sourceOf,
  wiresOf,
  type Change,
  type Graph,
  type Kind,
  type Source,
  type Wire,
} from "./wires";

/** Where v1 had the data's node, so that imported positions line up with it. */
const DATA_PLACE = { x: 40, y: 40 };

function buildNodes(graph: Graph, projectId: string): GraphNode[] {
  return [
    {
      id: DATA_ID,
      type: "data",
      position: DATA_PLACE,
      data: { graph },
      draggable: false,
      selectable: false,
      deletable: false,
      ariaLabel: "Data columns",
    },
    ...graph.columns.map(
      (column): GraphNode => ({
        id: column.id,
        type: "column",
        position: { x: column.x, y: column.y },
        data: { column, graph, projectId },
        deletable: false,
        ariaLabel: `Column ${column.name}`,
      }),
    ),
  ];
}

/** Keeps sizes and selection. A node the server has no position for stays where
 * it is: wiring it does not move it. */
function merge(before: GraphNode[], after: GraphNode[]): GraphNode[] {
  const old = new Map(before.map((node) => [node.id, node]));
  return after.map((node) => {
    const was = old.get(node.id);
    if (!was) return node;
    const fixed = node.type === "column" && node.data.column.placed !== "auto" && !was.dragging;
    return { ...was, data: node.data, position: fixed ? node.position : was.position } as GraphNode;
  });
}

/** A wire's end as a column of the data or an output column. */
function sourceFrom(node: string, handle: string | null | undefined): Source {
  return node === DATA_ID ? { input: Number(handle?.slice("in-".length)) } : { column: node };
}

function labelOf(graph: Graph, wire: Wire): string {
  const column = graph.columns.find((c) => c.id === wire.target)?.name;
  return wire.kind === "context"
    ? `${wire.name} is context of ${column}`
    : `${wire.name} decides whether ${column} runs`;
}

function buildEdges(graph: Graph, selected: Set<string>, focus: string | null): WireEdgeType[] {
  return wiresOf(graph).flatMap((wire) => {
    const from = sourceOf(graph, wire.target, wire.name);
    if (!from) return []; // the node says why
    const source = "input" in from ? DATA_ID : from.column;
    const sourceHandle = "input" in from ? `in-${from.input}` : "out";
    const id = `${wire.kind}:${source}:${sourceHandle}:${wire.target}`;
    const lit = focus === source || focus === wire.target;
    const label = labelOf(graph, wire);
    return [
      {
        id,
        type: "wire" as const,
        source,
        sourceHandle,
        target: wire.target,
        targetHandle: wire.kind,
        selected: selected.has(id),
        className: `wire-${wire.kind}${focus ? (lit ? " wire-lit" : " wire-dim") : ""}`,
        ariaLabel: label,
        data: { wire, label },
      },
    ];
  });
}

export default function GraphCanvas({
  graph,
  projectId,
  onChange,
  onMove,
  onOpen,
}: {
  graph: Graph;
  projectId: string;
  onChange: (changes: Change[]) => void;
  onMove: (columnId: string, x: number, y: number) => void;
  onOpen: (columnId: string) => void;
}) {
  const [nodes, setNodes] = useState(() => buildNodes(graph, projectId));
  const [seen, setSeen] = useState(graph);
  if (seen !== graph) {
    setSeen(graph);
    setNodes((before) => merge(before, buildNodes(graph, projectId)));
  }
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [hovered, setHovered] = useState<string | null>(null);

  const focus = hovered ?? nodes.find((node) => node.selected)?.id ?? null;
  const edges = buildEdges(graph, selected, focus);

  const onNodesChange: OnNodesChange<GraphNode> = (changes) => {
    setNodes((before) => changes.applyTo(before));
    // A drag that ended, or an arrow key on a selected node.
    for (const change of changes.getByType("position")) {
      if (change.dragging === false && change.position) {
        onMove(change.id, change.position.x, change.position.y);
      }
    }
  };

  const onEdgesChange: OnEdgesChange<WireEdgeType> = (changes) => {
    const picks = changes.getByType("select");
    if (picks.length === 0) return;
    setSelected((before) => {
      const next = new Set(before);
      for (const pick of picks) {
        if (pick.selected) next.add(pick.id);
        else next.delete(pick.id);
      }
      return next;
    });
  };

  const changeFor = (wire: Connection | WireEdgeType) => {
    const kind = wire.targetHandle;
    if (kind !== "context" && kind !== "condition") return null;
    return connect(graph, sourceFrom(wire.source, wire.sourceHandle), wire.target, kind as Kind);
  };

  const onNodeClick = (event: MouseEvent, node: GraphNode) => {
    // A dot starts or ends a wire; a link or button does its own thing.
    if ((event.target as Element).closest("a, button, .react-flow__handle")) return;
    if (node.type === "column") onOpen(node.id);
  };

  return (
    <ReactFlow<GraphNode, WireEdgeType>
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      edgeTypes={edgeTypes}
      onNodesChange={onNodesChange}
      onEdgesChange={onEdgesChange}
      onNodeClick={onNodeClick}
      onNodeMouseEnter={(_, node) => setHovered(node.id)}
      onNodeMouseLeave={() => setHovered(null)}
      isValidConnection={(wire) => changeFor(wire) !== null}
      onConnect={(wire) => {
        const change = changeFor(wire);
        if (change) onChange([change]);
      }}
      onEdgesDelete={(cut) => {
        setSelected(new Set());
        onChange(
          disconnect(
            graph,
            cut.flatMap((edge) => (edge.data ? [edge.data.wire] : [])),
          ),
        );
      }}
      deleteKeyCode={["Delete", "Backspace"]}
      // No selection box: it picks every wire of the columns in it, and one
      // Delete would then cut them all. Wires are picked one by one.
      selectionKeyCode={null}
      selectNodesOnDrag={false}
      nodeDragThreshold={4}
      fitView
      fitViewOptions={{ padding: 0.1, maxZoom: 1 }}
      minZoom={0.2}
      maxZoom={1.75}
    >
      <Controls showInteractive={false} />
    </ReactFlow>
  );
}
