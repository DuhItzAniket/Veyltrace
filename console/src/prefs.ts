// What the console remembers between launches besides the connection and the theme (docs/06 §5.6):
// the dataset last chosen on the case list, the last page, so the desktop and phone apps reopen
// where the person was (a browser does not: App.tsx), and whether the first-run guide was finished
// or skipped (or opened and still pending). All are kept in this device's localStorage and never sent anywhere.

const DATASET_KEY = "veyltrace.dataset";
const ROUTE_KEY = "veyltrace.route";
const ONBOARDED_KEY = "veyltrace.onboarded";

function read(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null; // storage blocked (private window): nothing is remembered
  }
}

function write(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Storage blocked: the choice lasts until the page reloads.
  }
}

function remove(key: string): void {
  try {
    window.localStorage.removeItem(key);
  } catch {
    // Storage blocked: nothing was saved either.
  }
}

/** `veyltrace.onboarded`: finished or skipped (the sample run and pairing count as finished). */
const ONBOARDED_DONE = "1";
/** `veyltrace.onboarded`: the guide opened by itself and was neither finished nor skipped yet. */
const ONBOARDED_PENDING = "pending";

/** True once the first-run guide was finished or skipped on this device (#685, Phase 3). */
export function loadOnboarded(): boolean {
  return read(ONBOARDED_KEY) === ONBOARDED_DONE;
}

export function saveOnboarded(): void {
  write(ONBOARDED_KEY, ONBOARDED_DONE);
}

/**
 * The first-run gate opened the guide: until Finish, Skip or the sample run, a start on the bare start
 * page opens it again, also after a restart partway through (an engine restart reloads the console
 * on "/", and by then the page memory says the device was used).
 */
export function markOnboardingPending(): void {
  if (read(ONBOARDED_KEY) !== ONBOARDED_DONE) write(ONBOARDED_KEY, ONBOARDED_PENDING);
}

/**
 * Whether a start on the bare start page opens the first-run guide: it was neither finished nor
 * skipped, and either the gate opened it before (pending) or the device never used the console.
 */
export function guideDue(): boolean {
  const state = read(ONBOARDED_KEY);
  if (state === ONBOARDED_DONE) return false;
  return state === ONBOARDED_PENDING || !usedBefore();
}

/** Settings > "Open the setup guide again". */
export function clearOnboarded(): void {
  remove(ONBOARDED_KEY);
}

/**
 * True when this device used the console before the first-run guide existed: it remembers a page
 * (any console since v1.0.1 saves one) or a dataset. Such a person is not shown the guide by itself;
 * Settings and Help still open it.
 */
export function usedBefore(): boolean {
  return read(ROUTE_KEY) !== null || read(DATASET_KEY) !== null;
}

/** The dataset last chosen on the case list, or null. */
export function loadDataset(): string | null {
  return read(DATASET_KEY);
}

export function saveDataset(dataset: string): void {
  write(DATASET_KEY, dataset);
}

/**
 * The pages worth reopening: the case list, a run and Live. Not Connection: reopened by itself it
 * would show no notice, since the 401 and no-gateway notices come from a page the gateway refused
 * (a phone app with no gateway saved would not say "No Veyltrace gateway answers here yet"), and it
 * is one tap away. Not the 404 page.
 */
const PAGE = /^\/(?:runs\/[^/]+|live)?$/;
/** Search keys that belong to one moment, not to the page: notices and open sheets. */
const MOMENTARY = ["reason", "trial", "rank", "atom", "card"];

/**
 * The route to reopen after a restart, or null for a page that is not worth reopening. One-off
 * notices (`?reason=`) and open sheets (`?trial=`, `?atom=`, `?card=`) are left out; filters and
 * views stay.
 */
export function routeToRemember(pathname: string, search: string): string | null {
  if (!PAGE.test(pathname)) return null;
  const params = new URLSearchParams(search);
  for (const key of MOMENTARY) params.delete(key);
  const query = params.toString();
  return query === "" ? pathname : `${pathname}?${query}`;
}

interface SavedRoute {
  /** The gateway the page belongs to: a run id means nothing on another gateway. */
  origin: string;
  route: string;
}

export function saveRoute(origin: string, route: string): void {
  write(ROUTE_KEY, JSON.stringify({ origin, route } satisfies SavedRoute));
}

/** The last page seen on the gateway at `origin`, or null when there is none for that gateway. */
export function loadRoute(origin: string): string | null {
  const raw = read(ROUTE_KEY);
  if (raw === null) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null) return null;
    if (!("origin" in parsed) || parsed.origin !== origin) return null;
    if (!("route" in parsed) || typeof parsed.route !== "string") return null;
    const route = parsed.route;
    const at = route.indexOf("?");
    const remembered =
      at === -1 ? routeToRemember(route, "") : routeToRemember(route.slice(0, at), route.slice(at));
    return remembered;
  } catch {
    return null;
  }
}
