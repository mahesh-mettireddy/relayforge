import { Background, Controls, type Edge, Handle, type Node, type NodeProps, Position, ReactFlow, ReactFlowProvider } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useMemo } from "react";
import { StatusBadge } from "../../components/StatusBadge";
import type { MissionEdge, MissionNode } from "./missionModel";

type NodeData = { node: MissionNode; selected: boolean; onSelect: (id: string) => void };

/** The select control is a real button, so keyboard users reach and activate every node with Tab and Enter (UI-63). */
function NodeCard({ data }: NodeProps<Node<NodeData>>) {
  const { node, selected, onSelect } = data;
  return (
    <div className={`w-52 rounded-md border bg-surface p-2 text-left text-sm ${selected ? "border-focus border-2" : "border-line"}`} data-node-kind={node.kind}>
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <button type="button" className="block w-full text-left" aria-pressed={selected} onClick={() => onSelect(node.id)}>
        <span className="block font-semibold">
          {node.title} <span className="text-xs font-normal text-muted">{node.kind}</span>
        </span>
        <span className="block text-xs text-muted">{node.summary}</span>
      </button>
      {node.status ? (
        <div className="mt-1">
          <StatusBadge status={node.status} />
        </div>
      ) : null}
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </div>
  );
}

const nodeTypes = { mission: NodeCard };

export function MissionGraph({ nodes, edges, selectedId, onSelect, reducedMotion }: { nodes: readonly MissionNode[]; edges: readonly MissionEdge[]; selectedId: string | undefined; onSelect: (id: string) => void; reducedMotion: boolean }) {
  const rfNodes = useMemo<Node<NodeData>[]>(
    () => nodes.map((n) => ({ id: n.id, type: "mission", position: { x: n.x, y: n.y }, data: { node: n, selected: n.id === selectedId, onSelect }, draggable: false, connectable: false })),
    [nodes, selectedId, onSelect],
  );
  const rfEdges = useMemo<Edge[]>(() => edges.map((e) => ({ id: e.id, source: e.source, target: e.target, animated: false, focusable: false })), [edges]);
  return (
    <div className="h-[28rem] w-full rounded-md border border-line" role="group" aria-label="Execution graph. The list view has the same information.">
      <ReactFlowProvider>
        <ReactFlow
          nodes={rfNodes}
          edges={rfEdges}
          nodeTypes={nodeTypes}
          fitView
          nodesDraggable={false}
          nodesConnectable={false}
          elementsSelectable={false}
          proOptions={{ hideAttribution: true }}
          {...(reducedMotion ? { fitViewOptions: { duration: 0 } } : { fitViewOptions: { duration: 200 } })}
        >
          <Background />
          <Controls showInteractive={false} fitViewOptions={{ duration: reducedMotion ? 0 : 200 }} />
        </ReactFlow>
      </ReactFlowProvider>
    </div>
  );
}

/** Same nodes in order, with the same status encoding. The default for reduced motion and narrow widths (UI-67). */
export function MissionList({ nodes, selectedId, onSelect }: { nodes: readonly MissionNode[]; selectedId: string | undefined; onSelect: (id: string) => void }) {
  return (
    <ol className="grid gap-2" aria-label="Execution steps">
      {nodes.map((n) => (
        <li key={n.id} className={`rounded-md border p-2 ${n.id === selectedId ? "border-focus border-2" : "border-line"}`} data-node-kind={n.kind}>
          <button type="button" className="block w-full text-left" aria-pressed={n.id === selectedId} onClick={() => onSelect(n.id)}>
            <span className="font-semibold">{n.title}</span> <span className="text-xs text-muted">{n.kind}</span>
            <span className="block text-sm text-muted">{n.summary}</span>
          </button>
          {n.status ? <div className="mt-1"><StatusBadge status={n.status} /></div> : null}
        </li>
      ))}
    </ol>
  );
}
