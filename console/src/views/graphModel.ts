// The propagation graph's display model (docs/06 §5.2 e): graph.nodes and graph.edges as they are,
// marked with what the verdict and the card say (candidate-set member, on the card path, entry).
// Sorted by id so the breadthfirst layout gets the same input order on every load; nothing here
// scores or ranks anything.
import type { GraphEdgesRow, GraphNodesRow, GraphView } from "../../../contracts/generated/ts/api";

export interface NodeView {
  id: string;
  kind: GraphNodesRow["kind"];
  isEntry: boolean;
  inSet: boolean;
  onPath: boolean;
  provenance: string[];
}

export interface EdgeView {
  id: string;
  src: string;
  dst: string;
  /** graph.edges.anomalous: true, false, or null when Causalith could not tell. */
  anomalous: boolean | null;
  onPath: boolean;
  weight: number;
  callsIncident: number | null;
  provenance: string[];
}

export interface GraphModel {
  nodes: NodeView[];
  edges: EdgeView[];
  /** Layout roots: the entry services, else the nodes nobody calls, else the first node. */
  roots: string[];
  /**
   * What a graph too large to read whole opens on (GraphCanvas.tsx): the card path from its
   * candidate to the entry service, else the candidate set, else the roots. The first is the anchor.
   */
  focus: string[];
}

const byId = <T extends { id: string }>(a: T, b: T) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);

/**
 * `path` is card.path, from the candidate to the entry service, against the call direction (03
 * §6.3); an edge is on it when it joins two consecutive path nodes in either direction.
 */
export function buildGraph(
  graph: GraphView,
  candidateSet: readonly string[],
  path: readonly string[],
): GraphModel {
  const members = new Set(candidateSet);
  const onPath = new Set(path);
  const pathPairs = new Set<string>();
  for (let i = 0; i + 1 < path.length; i++) {
    const a = path[i] ?? "";
    const b = path[i + 1] ?? "";
    pathPairs.add(`${a}->${b}`);
    pathPairs.add(`${b}->${a}`);
  }
  const nodes: NodeView[] = graph.nodes
    .map((n) => ({
      id: n.node,
      kind: n.kind,
      isEntry: n.is_entry,
      inSet: members.has(n.node),
      onPath: onPath.has(n.node),
      provenance: [...n.provenance],
    }))
    .sort(byId);
  const known = new Set(nodes.map((n) => n.id));
  const edges: EdgeView[] = graph.edges
    .filter((e: GraphEdgesRow) => known.has(e.src) && known.has(e.dst))
    .map((e) => ({
      id: `${e.src}->${e.dst}`,
      src: e.src,
      dst: e.dst,
      anomalous: e.anomalous,
      onPath: pathPairs.has(`${e.src}->${e.dst}`),
      weight: e.weight,
      callsIncident: e.calls_incident,
      provenance: [...e.provenance],
    }))
    .sort(byId);
  const entries = nodes.filter((n) => n.isEntry).map((n) => n.id);
  const called = new Set(edges.map((e) => e.dst));
  const uncalled = nodes.filter((n) => !called.has(n.id)).map((n) => n.id);
  const first = nodes[0]?.id;
  const roots =
    entries.length > 0 ? entries : uncalled.length > 0 ? uncalled : first === undefined ? [] : [first];
  const drawn = (ids: readonly string[]) => [...new Set(ids)].filter((id) => known.has(id));
  const pathNodes = drawn(path);
  const setNodes = drawn(candidateSet);
  const focus = pathNodes.length > 0 ? pathNodes : setNodes.length > 0 ? setNodes : roots;
  return { nodes, edges, roots, focus };
}

/** "yes", "no" or "unknown" for graph.edges.anomalous (null). */
export function anomalousText(value: boolean | null): string {
  return value === null ? "unknown" : value ? "yes" : "no";
}

/**
 * Depth and widest level of the breadthfirst layout (display sizing only): levels by shortest
 * caller-to-callee distance from the roots, as Cytoscape's directed breadthfirst places them; a node
 * no root reaches starts its own tree on level 0.
 */
export function layoutShape(model: GraphModel): { depth: number; breadth: number } {
  const level = new Map<string, number>(model.roots.map((r) => [r, 0]));
  const out = new Map<string, string[]>();
  for (const e of model.edges) out.set(e.src, [...(out.get(e.src) ?? []), e.dst]);
  const queue = [...model.roots];
  // An array iterator also visits the items pushed while it runs: a plain FIFO walk.
  for (const at of queue) {
    for (const next of out.get(at) ?? []) {
      if (level.has(next)) continue;
      level.set(next, (level.get(at) ?? 0) + 1);
      queue.push(next);
    }
  }
  for (const n of model.nodes) if (!level.has(n.id)) level.set(n.id, 0);
  const counts = new Map<number, number>();
  for (const l of level.values()) counts.set(l, (counts.get(l) ?? 0) + 1);
  return {
    depth: Math.max(1, counts.size),
    breadth: Math.max(1, ...counts.values()),
  };
}
