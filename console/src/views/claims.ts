// claim_check atoms for display (docs/06 §5.2 d and g): pivot them into a predicate × candidate
// matrix of `holds`, and find the atom that checked a proposal's claim. Both only arrange atoms
// FaultLoom wrote; nothing is evaluated or scored here.
import type { Claim, EvidenceRow } from "../../../contracts/generated/ts/api";

type Args = Record<string, unknown>;

/** A canonical key for (predicate, args): keys sorted, numbers as numbers (3 and 3.0 match). */
export function claimKey(predicate: string, args: Args): string {
  const keys = Object.keys(args).sort();
  return `${predicate}(${keys.map((k) => `${k}=${JSON.stringify(args[k])}`).join(", ")})`;
}

function parseArgs(json: string): Args {
  try {
    const value: unknown = JSON.parse(json);
    return typeof value === "object" && value !== null ? (value as Args) : {};
  } catch {
    return {};
  }
}

export function atomKey(row: EvidenceRow): string {
  return claimKey(row.predicate ?? row.kind, parseArgs(row.args_json));
}

export interface Matrix {
  /** Row keys (predicate with its arguments), sorted. */
  rows: string[];
  /** Candidates in the given order, then any others the atoms name, sorted. */
  columns: string[];
  cell: (row: string, column: string) => EvidenceRow | undefined;
}

export function claimMatrix(atoms: readonly EvidenceRow[], order: readonly string[]): Matrix {
  const checks = atoms.filter((a) => a.origin === "claim_check");
  const cells = new Map<string, EvidenceRow>();
  const rows = new Set<string>();
  const named = new Set<string>();
  for (const a of checks) {
    const key = atomKey(a);
    rows.add(key);
    named.add(a.candidate);
    cells.set(`${key}\u0000${a.candidate}`, a);
  }
  const ordered = [...new Set(order)].filter((c) => named.has(c));
  const rest = [...named].filter((c) => !ordered.includes(c)).sort();
  return {
    rows: [...rows].sort(),
    columns: [...ordered, ...rest],
    cell: (row, column) => cells.get(`${row}\u0000${column}`),
  };
}

/** The claim_check atom FaultLoom wrote for this claim on `candidate`, if any. */
export function checkFor(
  claim: Claim,
  candidate: string,
  atoms: readonly EvidenceRow[],
): EvidenceRow | undefined {
  const key = claimKey(claim.predicate, claim.args);
  return atoms.find((a) => a.origin === "claim_check" && a.candidate === candidate && atomKey(a) === key);
}

/** holds as a word and a shape (06 §5.3 rule 6). */
export function holdsText(holds: boolean | null | undefined): {
  shape: string;
  word: string;
  tone: "ok" | "bad" | "off";
} {
  if (holds === true) return { shape: "✔", word: "holds", tone: "ok" };
  if (holds === false) return { shape: "✖", word: "does not hold", tone: "bad" };
  return { shape: "–", word: holds === null ? "n/a" : "not checked", tone: "off" };
}
