// Console app shell (docs/06 §5.2, §5.6): header with the Veyltrace mark, main navigation, search,
// the gateway health chip and the offline banner (the theme is chosen in Settings > Appearance:
// audits AND-12, "Visual appeal" 6); routes for the case list, run view,
// live view, the Connection screen and the Devices page (pairing and revoking, ADR
// 20261204-ak-connections-and-security). Server state lives in TanStack Query, UI selection in the URL.
// The console remembers the page it shows, and the desktop and phone apps reopen it after a restart
// (prefs.ts); a browser opened on "/" shows the case list.
import { QueryClient, QueryClientProvider, focusManager } from "@tanstack/react-query";
import { type RefObject, useEffect, useRef, useState } from "react";
import {
  BrowserRouter,
  HashRouter,
  Link,
  NavLink,
  Route,
  Routes,
  matchPath,
  useLocation,
  useNavigate,
} from "react-router";

import {
  ApiError,
  LinkError,
  NO_GATEWAY_EVENT,
  PIN_MISMATCH_EVENT,
  UNAUTHORIZED_EVENT,
  inApp,
  isUnreachable,
  phoneLink,
  resolvedOrigin,
} from "./api";
import { guideDue, loadRoute, routeToRemember, saveRoute } from "./prefs";
import { CaseList } from "./views/CaseList";
import { Connection } from "./views/Connection";
import { Devices } from "./views/Devices";
import { HealthChip } from "./views/Health";
import { Help } from "./views/Help";
import { Import } from "./views/Import";
import { Live } from "./views/Live";
import { OfflineBanner } from "./views/Offline";
import { ReportPage } from "./views/Report";
import { RunView } from "./views/RunView";
import { HeaderSearch, Search } from "./views/Search";
import { Settings } from "./views/Settings";
import { Shortcuts } from "./views/Shortcuts";
import { useDocumentTitle } from "./title";
import { FirstRunGate, Welcome, clearGuideStarting, guideIsStarting } from "./views/Welcome";

/** The Veyltrace mark: a V of two trace lines meeting at a root node. Decorative; the name is text. */
export function BrandMark({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" focusable="false">
      <rect width="32" height="32" rx="8" fill="var(--brand)" />
      <path
        d="M8.5 9.5 L16 22.5 L23.5 9.5"
        fill="none"
        stroke="var(--on-brand)"
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M12.2 16 H19.8"
        stroke="var(--on-brand)"
        strokeWidth="1.6"
        strokeLinecap="round"
        opacity="0.55"
      />
      <circle cx="8.5" cy="9.5" r="2.3" fill="var(--on-brand)" />
      <circle cx="23.5" cy="9.5" r="2.3" fill="var(--on-brand)" />
      <circle cx="16" cy="22.5" r="3.4" fill="var(--on-brand)" />
      <circle cx="16" cy="22.5" r="1.4" fill="var(--brand)" />
    </svg>
  );
}

/**
 * Whether a refused request on page `here` opens the Connection screen for `reason`. Not again from
 * Connection itself (several requests of one page are refused at once). Not over the first-run
 * guide, which says itself what is missing and whose pairing step opens Connection, nor while the
 * guide is opening (`guideStarting`: on a phone's first start the "no gateway" event could land
 * before the guide's first render, #685). A changed certificate (`pin-mismatch`) is a warning the
 * guide does not explain, so it always opens Connection.
 */
export function connectionRedirectAllowed(here: string, reason: string, guideStarting: boolean): boolean {
  if (here.startsWith("/connection")) return false;
  if (reason === "pin-mismatch") return true;
  return !(here.startsWith("/welcome") || guideStarting);
}

/**
 * Opens the Connection screen whenever the gateway answers 401, when no gateway answers at all (the
 * phone app's first start), or when the phone app's link finds another certificate than the paired
 * one; api.ts dispatches the three events.
 */
function AuthWatcher() {
  const navigate = useNavigate();
  const location = useLocation();
  // The page that was refused, so Save on the Connection screen can return to it.
  const here = useRef("/");
  useEffect(() => {
    here.current = `${location.pathname}${location.search}`;
    // The guide's opening window ends when the app leaves the bare start page, wherever it went:
    // to the guide, or to Connection for a changed certificate (then the guide never shows, and a
    // flag left set would drop every later Connection redirect, #685 review of d90cdb07).
    if (location.pathname !== "/") clearGuideStarting();
  }, [location]);
  useEffect(() => {
    const open = (reason: string) => {
      // Several requests of one page are often refused at once: the first one leads to the
      // Connection screen, and the others must not replace the page it came from.
      if (!connectionRedirectAllowed(here.current, reason, guideIsStarting())) return;
      // Replace the refused page: Back must not land on it again, nor on a stale notice later.
      void navigate(`/connection?reason=${reason}`, { replace: true, state: { from: here.current } });
    };
    const onUnauthorized = () => {
      open("unauthorized");
    };
    const onNoGateway = () => {
      open("no-gateway");
    };
    const onPinMismatch = () => {
      open("pin-mismatch");
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    window.addEventListener(NO_GATEWAY_EVENT, onNoGateway);
    window.addEventListener(PIN_MISMATCH_EVENT, onPinMismatch);
    return () => {
      window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
      window.removeEventListener(NO_GATEWAY_EVENT, onNoGateway);
      window.removeEventListener(PIN_MISMATCH_EVENT, onPinMismatch);
    };
  }, [navigate]);
  return null;
}

/**
 * Remembers the page on screen (without notices or open sheets) for the gateway in use, and with
 * `restore`, reopens it once when the app starts on the bare start page: the desktop and phone apps
 * always start on "/", so after a restart (or an engine restart) the person is back where they were.
 * Only the apps restore: in a browser, an address typed as "/" means the case list.
 */
function RouteMemory({ restore }: { restore: boolean }) {
  const navigate = useNavigate();
  const location = useLocation();
  // Only the location the app started on counts; later ones are the person's own navigation.
  const start = useRef(`${location.pathname}${location.search}`);
  // Read before any effect remembers this start: the first-run guide (FirstRunGate) wins over the
  // remembered page while it is due, so the two never both navigate.
  const [guide] = useState(guideDue);
  const restored = useRef(false);
  useEffect(() => {
    if (!restore || restored.current) return;
    restored.current = true;
    if (start.current !== "/" || guide) return;
    const route = loadRoute(resolvedOrigin());
    if (route !== null && route !== "/") void navigate(route, { replace: true });
  }, [restore, guide, navigate]);
  useEffect(() => {
    const route = routeToRemember(location.pathname, location.search);
    if (route !== null) saveRoute(resolvedOrigin(), route);
  }, [location]);
  return null;
}

/**
 * Keeps `--app-header-h` on <html> at the sticky header's height, which changes with the screen
 * width (the phone header wraps) and with the offline banner: the run view's section bar sticks just
 * under the header, and the parts it jumps to stop below both.
 */
function useHeaderHeight(header: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const element = header.current;
    if (element === null || typeof ResizeObserver === "undefined") return;
    const root = document.documentElement;
    const measure = () => {
      root.style.setProperty(
        "--app-header-h",
        `${String(Math.ceil(element.getBoundingClientRect().height))}px`,
      );
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => {
      observer.disconnect();
      root.style.removeProperty("--app-header-h");
    };
  }, [header]);
}

/**
 * Which ends of the main navigation have more links out of view, so a narrow header fades that end
 * (styles.css `.nav[data-more]`) instead of cutting a word off with nothing to say it scrolls.
 */
function useScrollMore(list: RefObject<HTMLElement | null>): string {
  const [more, setMore] = useState("");
  useEffect(() => {
    const element = list.current;
    if (element === null) return;
    const measure = () => {
      const left = element.scrollLeft > 1;
      const right = element.scrollLeft + element.clientWidth < element.scrollWidth - 1;
      setMore(left && right ? "both" : left ? "left" : right ? "right" : "");
    };
    measure();
    element.addEventListener("scroll", measure, { passive: true });
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(element);
    return () => {
      element.removeEventListener("scroll", measure);
      observer?.disconnect();
    };
  }, [list]);
  return more;
}

function NotFound() {
  useDocumentTitle("Page not found");
  return (
    <section aria-labelledby="not-found-heading">
      <div className="page-head">
        <div>
          <h2 id="not-found-heading">Page not found</h2>
          <p className="muted">There is no page at this address in Veyltrace.</p>
        </div>
      </div>
      <div className="empty">
        <p>No such page.</p>
        <p>
          <Link to="/">Back to the cases</Link> · <Link to="/help">Help</Link>
        </p>
      </div>
    </section>
  );
}

export function AppRoutes({ restoreRoute = false }: { restoreRoute?: boolean }) {
  const { pathname } = useLocation();
  const casesCurrent = pathname === "/" || pathname.startsWith("/runs/");
  // The Connection screen is reached from Settings (and the health panel): Settings stays current.
  const settingsCurrent = pathname === "/settings" || pathname === "/connection";
  // The desktop app is the product itself: no "console" sub-label there (audit W-13).
  const desktopApp = inApp() && phoneLink() === null;
  const navList = useRef<HTMLUListElement>(null);
  const more = useScrollMore(navList);
  // The printable report (Report.tsx) is a page of its own: the app header is hidden above it, and
  // the report has its own <h1>. The offline banner still shows there, above the report (not printed).
  const report = matchPath("/runs/:runId/report", pathname) !== null;
  const header = useRef<HTMLElement>(null);
  useHeaderHeight(header);
  return (
    <>
      <a
        className="skip-link"
        href="#main"
        onClick={(e) => {
          // Focus the content without touching the URL, like the run view's in-page links: in the
          // phone app's hash router "#main" reads as a page that does not exist.
          const main = document.getElementById("main");
          if (main === null) return;
          e.preventDefault();
          main.focus();
        }}
      >
        Skip to content
      </a>
      <AuthWatcher />
      <RouteMemory restore={restoreRoute} />
      <FirstRunGate />
      <Shortcuts />
      <header className="app-header" ref={header} hidden={report}>
        <div className="app-header-inner">
          <h1 className="brand">
            <Link to="/" className="brand">
              <BrandMark />
              <span>
                Veyltrace
                {!desktopApp && (
                  <>
                    {" "}
                    <span className="brand-sub">console</span>
                  </>
                )}
              </span>
            </Link>
          </h1>
          <nav aria-label="Main" className="nav" data-more={more === "" ? undefined : more}>
            <ul ref={navList}>
              <li>
                {/* A run belongs to the case list, so Cases stays current on /runs/<id>. */}
                <Link to="/" aria-current={casesCurrent ? "page" : undefined}>
                  Cases
                </Link>
              </li>
              <li>
                <NavLink to="/live">Live</NavLink>
              </li>
              <li>
                <NavLink to="/devices">Devices</NavLink>
              </li>
              <li>
                <NavLink to="/help">Help</NavLink>
              </li>
              <li>
                <Link to="/settings" aria-current={settingsCurrent ? "page" : undefined}>
                  Settings
                </Link>
              </li>
            </ul>
          </nav>
          <div className="header-tools">
            <HeaderSearch />
            <HealthChip />
          </div>
        </div>
        {!report && <OfflineBanner />}
      </header>
      {report && <OfflineBanner />}
      <main id="main" className="page" tabIndex={-1}>
        <Routes>
          <Route path="/" element={<CaseList />} />
          <Route path="/runs/:runId" element={<RunView />} />
          <Route path="/runs/:runId/report" element={<ReportPage />} />
          <Route path="/live" element={<Live />} />
          <Route path="/devices" element={<Devices />} />
          <Route path="/connection" element={<Connection />} />
          <Route path="/welcome" element={<Welcome />} />
          <Route path="/help" element={<Help />} />
          <Route path="/help/:topic" element={<Help />} />
          <Route path="/import" element={<Import />} />
          <Route path="/search" element={<Search />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
    </>
  );
}

const RETRIES = 2; // a priori: one dropped request (1 s, then 2 s back-off) does not open the offline banner

/** Worth another try: no answer came, or the gateway failed (5xx). A 4xx (404, 401, 409) will not
 * change on a retry, a reply that could not be read would not either, nor a refusal of the phone
 * app's link. */
export function retryable(error: unknown): boolean {
  if (isUnreachable(error)) return true;
  // The phone app's link refused the request (a changed certificate, a failed TLS handshake, a bad
  // target or key): asking again gives the same answer. Its "unreachable" is GatewayUnreachable.
  if (error instanceof LinkError) return false;
  return error instanceof ApiError && error.status >= 500;
}

/** The app's query client: its retry policy and when queries go out (tests build one the same way). */
export function newQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: (count, error) => count < RETRIES && retryable(error),
        // The gateway is often this machine (127.0.0.1), which the browser's "offline" flag says
        // nothing about: always send the request, and let its answer or failure tell (Offline.tsx).
        networkMode: "always",
        // networkMode "always" turns this off by default; stale data still refetches when the
        // device comes back online (06 §5.1).
        refetchOnReconnect: true,
      },
      mutations: { networkMode: "always" },
    },
  });
}

const client = newQueryClient();

// Refetch stale data when the app comes back to the foreground (visibilitychange, the default) and
// also when its window gets the focus: a desktop window that was only behind another one is never
// hidden, so it fires `focus` but no visibilitychange.
focusManager.setEventListener((onFocus) => {
  const listener = () => {
    onFocus();
  };
  window.addEventListener("visibilitychange", listener, false);
  window.addEventListener("focus", listener, false);
  return () => {
    window.removeEventListener("visibilitychange", listener);
    window.removeEventListener("focus", listener);
  };
});

// A webview that loads the console from a non-http(s) scheme (a phone shell's bundled assets) has no
// server to fall back to index.html for deep links, so it routes by hash instead.
const Router =
  window.location.protocol === "http:" || window.location.protocol === "https:" ? BrowserRouter : HashRouter;

export function App() {
  return (
    <QueryClientProvider client={client}>
      <Router>
        <AppRoutes restoreRoute={inApp()} />
      </Router>
    </QueryClientProvider>
  );
}
