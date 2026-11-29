// Console app shell (docs/06 §5.2, §5.6): header with the Veyltrace mark, main navigation, the
// gateway health chip and the theme switch; routes for the case list, run view, live view and the
// Connection screen. Server state lives in TanStack Query, UI selection in the URL.
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import {
  BrowserRouter,
  HashRouter,
  Link,
  NavLink,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router";

import {
  ApiError,
  NO_GATEWAY_EVENT,
  UNAUTHORIZED_EVENT,
  api,
  gatewayOrigin,
  pageHasNoGateway,
  resolvedOrigin,
} from "./api";
import { CaseList } from "./views/CaseList";
import { Connection } from "./views/Connection";
import { Live } from "./views/Live";
import { RunView } from "./views/RunView";
import { ThemeSwitch } from "./views/ThemeSwitch";
import { Chip } from "./views/ui";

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

/** Gateway health from GET /health (06 §3.2): status as word and shape, details on demand. */
function HealthChip() {
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => api.health(),
    staleTime: 30_000,
    refetchInterval: 30_000,
  });
  const box = useRef<HTMLDetailsElement>(null);
  const location = useLocation();
  useEffect(() => {
    if (box.current !== null) box.current.open = false;
  }, [location]);
  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (box.current?.open === true && e.target instanceof Node && !box.current.contains(e.target)) {
        box.current.open = false;
      }
    };
    document.addEventListener("click", onClick);
    return () => {
      document.removeEventListener("click", onClick);
    };
  }, []);
  const h = health.data;
  const origin = gatewayOrigin();
  // The phone app's first start: nothing is set up yet, which is not a failure (no red ✖).
  const unset = origin === "" && pageHasNoGateway();
  const statusWord = unset
    ? "not set up"
    : health.error !== null
      ? "unreachable"
      : h === undefined
        ? "checking"
        : h.status === "ok"
          ? "ok"
          : "degraded";
  const chip = unset ? (
    <Chip tone="neutral" shape="○">
      <span className="chip-label">No gateway set</span>
    </Chip>
  ) : health.error !== null ? (
    <Chip tone="bad" shape="✖">
      <span className="chip-label">Gateway unreachable</span>
    </Chip>
  ) : h === undefined ? (
    <Chip tone="neutral" shape="○">
      <span className="chip-label">Checking gateway…</span>
    </Chip>
  ) : h.status === "ok" ? (
    <Chip tone="ok" shape="●">
      <span className="chip-label">Gateway ok</span>
    </Chip>
  ) : (
    <Chip tone="warn" shape="▲">
      <span className="chip-label">Gateway degraded</span>
    </Chip>
  );
  return (
    <details className="health" ref={box}>
      <summary aria-label={`Gateway health: ${statusWord}`}>{chip}</summary>
      <div className="health-panel">
        <h2>Gateway</h2>
        {unset ? (
          <p>
            No gateway is set on this device yet. <Link to="/connection">Connect to one</Link>.
          </p>
        ) : (
          health.error !== null && (
            <p>
              {health.error.message}. <Link to="/connection">Check the connection</Link>.
            </p>
          )
        )}
        <dl className="rows">
          <dt>Address</dt>
          <dd>
            <code>{resolvedOrigin() === "" ? "none" : resolvedOrigin()}</code>
          </dd>
          {h !== undefined && (
            <>
              <dt>Version</dt>
              <dd>
                {h.version} · <code title={h.code_commit}>{h.code_commit.slice(0, 12)}</code>
              </dd>
              <dt>AI default</dt>
              <dd>
                {h.ai.default_mode} · {h.ai.provider} {h.ai.model}
              </dd>
              <dt>Model reachable</dt>
              <dd>{h.ai.reachable === null ? "not probed" : h.ai.reachable ? "yes" : "no"}</dd>
              <dt>Live</dt>
              <dd>
                {h.live.enabled ? "enabled" : "disabled"}
                {h.live.enabled ? (h.live.receiving ? ", receiving" : ", not receiving") : ""}
              </dd>
            </>
          )}
        </dl>
      </div>
    </details>
  );
}

/**
 * Opens the Connection screen whenever the gateway answers 401, or when no gateway answers at all
 * (the phone app's first start); api.ts dispatches both events.
 */
function AuthWatcher() {
  const navigate = useNavigate();
  useEffect(() => {
    const onUnauthorized = () => {
      void navigate("/connection?reason=unauthorized", { replace: true });
    };
    const onNoGateway = () => {
      void navigate("/connection?reason=no-gateway", { replace: true });
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    window.addEventListener(NO_GATEWAY_EVENT, onNoGateway);
    return () => {
      window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
      window.removeEventListener(NO_GATEWAY_EVENT, onNoGateway);
    };
  }, [navigate]);
  return null;
}

function NotFound() {
  return (
    <div className="empty">
      <p>No such page.</p>
      <Link to="/">Back to the cases</Link>
    </div>
  );
}

export function AppRoutes() {
  const { pathname } = useLocation();
  const casesCurrent = pathname === "/" || pathname.startsWith("/runs/");
  return (
    <>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <AuthWatcher />
      <header className="app-header">
        <div className="app-header-inner">
          <h1 className="brand">
            <Link to="/" className="brand">
              <BrandMark />
              <span>
                Veyltrace <span className="brand-sub">console</span>
              </span>
            </Link>
          </h1>
          <nav aria-label="Main" className="nav">
            <ul>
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
                <NavLink to="/connection">Connection</NavLink>
              </li>
            </ul>
          </nav>
          <div className="header-tools">
            <HealthChip />
            <ThemeSwitch />
          </div>
        </div>
      </header>
      <main id="main" className="page" tabIndex={-1}>
        <Routes>
          <Route path="/" element={<CaseList />} />
          <Route path="/runs/:runId" element={<RunView />} />
          <Route path="/live" element={<Live />} />
          <Route path="/connection" element={<Connection />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
    </>
  );
}

// One retry for network and 5xx failures; a 4xx (404, 401, 409) will not change on a retry.
const client = new QueryClient({
  defaultOptions: {
    queries: { retry: (count, error) => count < 1 && !(error instanceof ApiError && error.status < 500) },
  },
});

// A webview that loads the console from a non-http(s) scheme (a phone shell's bundled assets) has no
// server to fall back to index.html for deep links, so it routes by hash instead.
const Router =
  window.location.protocol === "http:" || window.location.protocol === "https:" ? BrowserRouter : HashRouter;

export function App() {
  return (
    <QueryClientProvider client={client}>
      <Router>
        <AppRoutes />
      </Router>
    </QueryClientProvider>
  );
}
