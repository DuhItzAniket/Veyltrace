// Console app shell (docs/06 §5.2, §5.6): header with the Veyltrace mark, main navigation, the
// gateway health chip and the theme switch; routes for the case list, run view, live view and the
// Connection screen. Server state lives in TanStack Query, UI selection in the URL.
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { type ReactNode, useEffect, useRef, useState } from "react";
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

import { ApiError, NO_GATEWAY_EVENT, UNAUTHORIZED_EVENT, api, gatewayOrigin } from "./api";
import { THEME_CHOICES, type ThemeChoice, applyTheme, loadTheme } from "./theme";
import { CaseList } from "./views/CaseList";
import { Connection } from "./views/Connection";
import { Live } from "./views/Live";
import { RunView } from "./views/RunView";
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

const THEME_ICON: Record<ThemeChoice, ReactNode> = {
  light: (
    <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <circle cx="8" cy="8" r="3.2" fill="currentColor" />
      <g stroke="currentColor" strokeWidth="1.4" strokeLinecap="round">
        <path d="M8 1.2v1.6M8 13.2v1.6M1.2 8h1.6M13.2 8h1.6M3.2 3.2l1.1 1.1M11.7 11.7l1.1 1.1M3.2 12.8l1.1-1.1M11.7 4.3l1.1-1.1" />
      </g>
    </svg>
  ),
  dark: (
    <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path d="M13.5 10.2A6 6 0 0 1 5.8 2.5a6 6 0 1 0 7.7 7.7Z" fill="currentColor" />
    </svg>
  ),
  system: (
    <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <rect
        x="1.5"
        y="2.5"
        width="13"
        height="9"
        rx="1.5"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.4"
      />
      <path d="M5.5 14h5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  ),
};
const THEME_LABEL: Record<ThemeChoice, string> = { light: "Light", dark: "Dark", system: "System" };

function ThemeSwitch() {
  const [choice, setChoice] = useState<ThemeChoice>(loadTheme);
  return (
    <fieldset className="theme-switch">
      <legend>Theme</legend>
      {THEME_CHOICES.map((c) => (
        <label key={c} title={`${THEME_LABEL[c]} theme`}>
          <input
            type="radio"
            name="theme"
            value={c}
            checked={choice === c}
            onChange={() => {
              setChoice(c);
              applyTheme(c);
            }}
          />
          {THEME_ICON[c]}
          <span className="label-text">{THEME_LABEL[c]}</span>
        </label>
      ))}
    </fieldset>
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
  const statusWord =
    health.error !== null
      ? "unreachable"
      : h === undefined
        ? "checking"
        : h.status === "ok"
          ? "ok"
          : "degraded";
  const chip =
    health.error !== null ? (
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
  const origin = gatewayOrigin();
  return (
    <details className="health" ref={box}>
      <summary aria-label={`Gateway health: ${statusWord}`}>{chip}</summary>
      <div className="health-panel">
        <h2>Gateway</h2>
        {health.error !== null && (
          <p>
            {health.error.message}. <Link to="/connection">Check the connection</Link>.
          </p>
        )}
        <dl className="rows">
          <dt>Address</dt>
          <dd>
            <code>{origin === "" ? window.location.origin : origin}</code>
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
                <NavLink to="/" end>
                  Cases
                </NavLink>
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
