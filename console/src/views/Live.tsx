// Live view (docs/06 §5.2 "/live"): for now the gateway's live state from /health and the live
// dataset's runs in the case list. The receiving indicator, buffer stats and "Diagnose now" panel
// build on this route.
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { api } from "../api";
import { Chip, Failure } from "./ui";

export function Live() {
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.health(), staleTime: 30_000 });
  const live = health.data?.live;
  return (
    <section aria-labelledby="live-heading">
      <div className="page-head">
        <div>
          <h2 id="live-heading">Live</h2>
          <p className="muted">OTLP telemetry the gateway receives, and the runs it diagnoses.</p>
        </div>
      </div>
      {health.error !== null && <Failure error={health.error} />}
      {live !== undefined && (
        <div className="card">
          <dl className="facts">
            <div>
              <dt>Receiver</dt>
              <dd>
                {live.enabled ? (
                  <Chip tone="ok" shape="●">
                    enabled
                  </Chip>
                ) : (
                  <Chip tone="off" shape="○">
                    disabled
                  </Chip>
                )}
              </dd>
            </div>
            <div>
              <dt>Telemetry</dt>
              <dd>
                {live.receiving ? (
                  <Chip tone="ok" shape="●">
                    receiving
                  </Chip>
                ) : (
                  <Chip tone="neutral" shape="○">
                    not receiving
                  </Chip>
                )}
              </dd>
            </div>
          </dl>
          {!live.enabled && (
            <p className="muted">
              Start the gateway with <code>live.enabled: true</code> in <code>config/gateway.yaml</code> to
              receive OTLP telemetry.
            </p>
          )}
          <p>
            <Link to="/?dataset=live">Live runs in the case list</Link>
          </p>
        </div>
      )}
    </section>
  );
}
