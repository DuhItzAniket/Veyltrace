// Evidence of the run view (docs/06 §5.2 d, §5.3 rule 2): the paged atom table with server-side
// filters, and the atom drawer every atom link opens (`?atom=`). Filters and page live in the URL,
// replacing the history entry (Back leaves the run, not the last filter); the drawer is pushed, so
// Back closes it. On a phone each page starts with its first rows and "Show more" adds the next ones
// (the 50 rows of a page were four phone screens; v1.0 Android audit AND-05); "Next page" there moves
// on from the last row shown and "Previous page" steps back by 10 rows, so no atom is skipped. With
// no candidate chosen, the table reads the whole (filtered) evidence once and puts the candidate set
// first, then the ranked services, then the rest (v1.0 W-22: atom-id order opened on services outside
// the candidate set). Display order only.
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router";

import type { EvidencePage, EvidenceRow } from "../../../contracts/generated/ts/api";
import { ApiError, api } from "../api";
import { useNarrowScreen } from "../tokens";
import { HelpLink } from "./Help";
import { AtomLink, Chip, Drawer, Failure, Pager, Skeleton, num, shownError, useCloseSheet } from "./ui";

const PAGE = 50; // atoms per page (a priori: one screen; the gateway default is 200)
const PHONE_ROWS = 10; // rows a phone shows first, and adds per "Show more" (a priori: about one screen)
// Most atoms the table reorders in the browser (a priori: api.page_limit_max's default, which the claim
// matrix also reads in one request). A run with more keeps the gateway's atom-id order, paged there.
const ORDER_MAX = 1000;

/** `items` with the services of `order` first, in that order, then the rest; stable within each. */
export function candidateFirst(items: readonly EvidenceRow[], order: readonly string[]): EvidenceRow[] {
  const place = new Map(order.map((service, i) => [service, i]));
  return items
    .map((row, i) => ({ row, i, at: place.get(row.candidate) ?? order.length }))
    .sort((a, b) => a.at - b.at || a.i - b.i)
    .map((x) => x.row);
}

// Keyed by the generated unions, so tsc fails if the contract vocabulary changes.
const KINDS = Object.keys({
  internal_anomaly: 1,
  external_anomaly: 1,
  onset_precedence: 1,
  propagation: 1,
  change_proximity: 1,
  peer_contrast: 1,
  spectrum: 1,
  critical_path_share: 1,
  self_time_share: 1,
  log_new_template: 1,
  log_error_rate: 1,
  silence: 1,
  edge_gap: 1,
  intervention: 1,
  claim_check: 1,
} satisfies Record<EvidenceRow["kind"], 1>);
const ORIGINS = Object.keys({ engine: 1, claim_check: 1 } satisfies Record<EvidenceRow["origin"], 1>);

function valueText(row: EvidenceRow): string {
  return row.unit === null ? num(row.value) : `${num(row.value)} ${row.unit}`;
}

export function AtomPanel({ runId }: { runId: string }) {
  const [params] = useSearchParams();
  const close = useCloseSheet(["atom"]);
  const atomId = params.get("atom");
  const atom = useQuery({
    queryKey: ["atom", runId, atomId],
    queryFn: () => api.atom(runId, atomId ?? ""),
    enabled: atomId !== null,
    staleTime: Infinity,
  });
  if (atomId === null) return null;
  const row = atom.data;
  const error = shownError(atom);
  return (
    <Drawer
      label={`Atom ${atomId}`}
      title={
        <>
          Atom <code>{atomId}</code>
        </>
      }
      onClose={close}
    >
      {error !== null && <Failure error={error} />}
      {row === undefined && error === null && <Skeleton label="Loading the atom…" lines={6} />}
      {row !== undefined && (
        <dl className="rows">
          <dt>Candidate</dt>
          <dd>{row.component === null ? row.candidate : `${row.candidate}/${row.component}`}</dd>
          <dt>Kind</dt>
          <dd>{row.kind}</dd>
          <dt>Predicate</dt>
          <dd>{row.predicate ?? "none"}</dd>
          <dt>Window</dt>
          <dd>{row.window}</dd>
          <dt>Value</dt>
          <dd title={String(row.value)} className="mono">
            {valueText(row)}
          </dd>
          <dt>Holds</dt>
          <dd>{row.holds === null ? "n/a" : String(row.holds)}</dd>
          <dt>Origin and producer</dt>
          <dd>
            {row.origin}, {row.producer}
          </dd>
          <dt>Arguments</dt>
          <dd>
            <code className="atom-args">{row.args_json}</code>
          </dd>
          <dt>Refs</dt>
          <dd>
            <ul className="plain">
              {row.refs.map((ref) => (
                <li key={ref}>
                  <code>{ref}</code>
                </li>
              ))}
            </ul>
          </dd>
        </dl>
      )}
    </Drawer>
  );
}

/**
 * `services` is the order rows are shown in with no candidate chosen (candidate set first, then rank)
 * and the order of the Candidate filter's options.
 */
export function EvidenceTable({ runId, services }: { runId: string; services: string[] }) {
  const [params, setParams] = useSearchParams();
  const filter = {
    candidate: params.get("ev_candidate") ?? undefined,
    kind: params.get("ev_kind") ?? undefined,
    origin: params.get("ev_origin") ?? undefined,
  };
  const offset = Number(params.get("ev_offset") ?? "0");
  // No candidate chosen: every matching atom in one request, reordered here.
  const whole = useQuery({
    queryKey: ["evidence", runId, "whole", filter.kind, filter.origin],
    queryFn: () =>
      api.evidence(runId, { kind: filter.kind, origin: filter.origin, limit: ORDER_MAX, offset: 0 }),
    enabled: filter.candidate === undefined,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  });
  const ordered = useMemo(
    () =>
      whole.data !== undefined && whole.data.total <= whole.data.items.length
        ? candidateFirst(whole.data.items, services)
        : null,
    [whole.data, services],
  );
  // A candidate chosen, too many atoms to reorder, or a gateway whose page limit is lower (422):
  // the gateway's pages, in atom-id order.
  const limitRefused = whole.error instanceof ApiError && whole.error.status === 422;
  const serverPaged =
    filter.candidate !== undefined || (whole.data !== undefined && ordered === null) || limitRefused;
  const page = useQuery({
    queryKey: ["evidence", runId, filter, offset],
    queryFn: () => api.evidence(runId, { ...filter, limit: PAGE, offset }),
    enabled: serverPaged,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  });
  // How many rows of this page a phone shows; another filter or page starts again at PHONE_ROWS.
  const narrow = useNarrowScreen();
  const pageKey = JSON.stringify([filter.candidate, filter.kind, filter.origin, offset]);
  const [more, setMore] = useState({ key: pageKey, rows: PHONE_ROWS });
  const phoneRows = more.key === pageKey ? more.rows : PHONE_ROWS;
  // After "Show more", the focus moves to the first row it added, where reading goes on.
  const body = useRef<HTMLTableSectionElement>(null);
  const focusRow = useRef<number | null>(null);
  useEffect(() => {
    const row = focusRow.current;
    if (row === null) return;
    focusRow.current = null;
    body.current?.rows.item(row)?.querySelector("a")?.focus();
  }, [more]);
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value === "") next.delete(key);
    else next.set(key, value);
    if (key !== "ev_offset") next.delete("ev_offset");
    setParams(next, { replace: true });
  };
  const select = (label: string, key: string, options: string[]) => (
    <label className="field">
      {label}
      <select
        value={params.get(key) ?? ""}
        onChange={(e) => {
          set(key, e.target.value);
        }}
      >
        <option value="">all</option>
        {options.map((o) => (
          <option key={o} value={o}>
            {o}
          </option>
        ))}
      </select>
    </label>
  );
  const data: EvidencePage | undefined = serverPaged
    ? page.data
    : ordered === null
      ? undefined
      : { items: ordered.slice(offset, offset + PAGE), total: ordered.length, limit: PAGE, offset };
  // The previous rows stay only while a new filter or page loads: a request that failed has no data,
  // so its error replaces them and they never look like its answer.
  const error = shownError(serverPaged ? page : whole);
  const rows = data === undefined ? [] : narrow ? data.items.slice(0, phoneRows) : data.items;
  const hidden = (data?.items.length ?? 0) - rows.length;
  return (
    <section aria-label="Evidence" className="card">
      <div className="card-head">
        <div className="title-row">
          <h3>Evidence</h3>
          <HelpLink topic="evidence" />
        </div>
        {data !== undefined && error === null && (
          <p aria-live="polite" className="muted">
            {data.total} atoms
            {rows.length > 0
              ? `, showing ${String(data.offset + 1)}–${String(data.offset + rows.length)}`
              : ""}
          </p>
        )}
      </div>
      {data !== undefined && error === null && rows.length > 0 && filter.candidate === undefined && (
        <p className="muted small">
          {!serverPaged
            ? "Candidate set first, then the other services by rank."
            : limitRefused
              ? "In atom order: this gateway's page limit is too low to put the candidate set first. Choose a candidate to see its atoms."
              : "In atom order: too many atoms to put the candidate set first. Choose a candidate to see its atoms."}
        </p>
      )}
      <div className="filters">
        {select("Candidate", "ev_candidate", services)} {select("Kind", "ev_kind", KINDS)}{" "}
        {select("Origin", "ev_origin", ORIGINS)}
      </div>
      {error !== null && <Failure error={error} />}
      {data === undefined && error === null && <Skeleton label="Loading the evidence…" lines={5} />}
      {data !== undefined && error === null && (
        <>
          <div className="table-wrap">
            <table className="scroll-table">
              <caption className="visually-hidden">Evidence atoms</caption>
              <thead>
                <tr>
                  <th scope="col">Atom</th>
                  <th scope="col">Candidate</th>
                  <th scope="col">Kind</th>
                  <th scope="col">Window</th>
                  <th scope="col">Value</th>
                  <th scope="col">Origin</th>
                </tr>
              </thead>
              <tbody ref={body}>
                {rows.map((row) => (
                  <tr key={row.atom_id}>
                    <th scope="row">
                      <AtomLink id={row.atom_id} />
                    </th>
                    <td>{row.candidate}</td>
                    <td>
                      <Chip tone="neutral">{row.kind}</Chip>
                    </td>
                    <td>{row.window}</td>
                    <td title={String(row.value)} className="num mono">
                      {valueText(row)}
                    </td>
                    <td>{row.origin}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.items.length === 0 && <p className="empty">No atoms match these filters.</p>}
          {hidden > 0 && (
            <div className="show-more">
              <button
                type="button"
                className="btn"
                onClick={() => {
                  focusRow.current = rows.length;
                  setMore({ key: pageKey, rows: rows.length + PHONE_ROWS });
                }}
              >
                Show more
              </button>
              <span className="muted small">{hidden} more on this page</span>
            </div>
          )}
          {/* On a phone Next goes on from the last row seen, and Previous steps back by the 10 rows
              a page opens with: by the rows shown it skipped atoms after "Show more" (31–50, then
              11–20). Each way the new page meets the rows seen, so no atom is skipped. */}
          <Pager
            offset={data.offset}
            limit={narrow && rows.length > 0 ? rows.length : data.limit}
            back={narrow ? PHONE_ROWS : data.limit}
            total={data.total}
            onPage={(next) => {
              set("ev_offset", String(next));
            }}
          />
        </>
      )}
    </section>
  );
}
