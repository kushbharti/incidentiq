import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ChevronDown, ChevronUp, Inbox, RefreshCw } from "lucide-react";
import { Badge, Button, Card, Select, Skeleton } from "../../components/ui/primitives";
import { EmptyState, ErrorState } from "../../components/feedback/States";
import { useAuth } from "../../lib/auth";
import { formatTimestamp, shortId } from "../../lib/utils";
import type { EventProcessingStatus } from "../../types/api";

const STATUS_TONE: Record<EventProcessingStatus, "neutral" | "blue" | "violet" | "success" | "warning" | "danger"> = {
  received: "blue",
  queued: "violet",
  processed: "success",
  duplicate: "warning",
  ignored: "neutral",
  failed: "danger",
};

export function IncomingEventsPage() {
  const { api, settings } = useAuth();
  const [statusFilter, setStatusFilter] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  const eventsQuery = useQuery({
    queryKey: ["incoming-events", settings.apiBaseUrl, statusFilter, sourceFilter],
    queryFn: ({ signal }) =>
      api.listIncomingEvents(
        {
          status: statusFilter || undefined,
          source: sourceFilter || undefined,
          limit: 100,
        },
        signal,
      ),
    refetchInterval: (q) =>
      q.state.data?.some((e) => e.processing_status === "queued") ? 3_000 : false,
  });

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-[#0F172A]">Incoming Events</h2>
          <p className="text-sm text-[#64748B]">
            Observed GitHub Actions webhooks and alert payloads, tracked separately from
            investigations.
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={eventsQuery.isFetching}
          onClick={() => void eventsQuery.refetch()}
        >
          <RefreshCw className={`w-3.5 h-3.5 ${eventsQuery.isFetching ? "iq-loader-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {eventsQuery.isError && (
        <ErrorState message={eventsQuery.error.message} onRetry={() => void eventsQuery.refetch()} />
      )}

      <Card className="overflow-hidden">
        <div className="p-4 border-b border-[#E2E8F0] flex flex-wrap gap-2.5">
          <Select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="sm:w-44"
            aria-label="Filter events by processing status"
          >
            <option value="">All statuses</option>
            <option value="queued">Queued</option>
            <option value="processed">Processed</option>
            <option value="received">Received</option>
            <option value="duplicate">Duplicate</option>
            <option value="ignored">Ignored</option>
            <option value="failed">Failed</option>
          </Select>
          <Select
            value={sourceFilter}
            onChange={(e) => setSourceFilter(e.target.value)}
            className="sm:w-48"
            aria-label="Filter events by source"
          >
            <option value="">All sources</option>
            <option value="github_actions">GitHub Actions</option>
            <option value="monitoring">Monitoring</option>
            <option value="github_issue">GitHub Issue</option>
            <option value="manual">Manual</option>
          </Select>
        </div>

        {eventsQuery.isLoading ? (
          <div className="p-5 space-y-3">
            {[1, 2, 3, 4].map((i) => (
              <Skeleton key={i} className="h-12 w-full" />
            ))}
          </div>
        ) : (eventsQuery.data ?? []).length === 0 ? (
          <EmptyState
            icon={<Inbox className="w-5 h-5" />}
            title="No incoming events recorded yet."
            description="Events appear automatically when GitHub Actions webhooks or alerts hit /api/v1/webhooks/github or /api/v1/incidents."
          />
        ) : (
          <div className="divide-y divide-[#E2E8F0]">
            {(eventsQuery.data ?? []).map((ev) => {
              const isOpen = Boolean(expanded[ev.event_id]);
              return (
                <div key={ev.event_id} className="p-4 hover:bg-[#F8FAFC] transition-colors space-y-2">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                    <div className="flex items-center gap-2 flex-wrap">
                      <Badge tone={STATUS_TONE[ev.processing_status] ?? "neutral"}>
                        {ev.processing_status}
                      </Badge>
                      <Badge tone={ev.summary?.environment === "demo" ? "violet" : "neutral"}>
                        {ev.summary?.environment === "demo" ? "demo" : "prod"}
                      </Badge>
                      <code className="font-mono text-xs font-semibold text-[#0F172A]">
                        {ev.event_type}
                      </code>
                      <span className="text-xs text-[#64748B]">·</span>
                      <span className="font-mono text-xs text-[#334155]">{ev.repo_or_service}</span>
                      <Badge tone="neutral">{ev.source.replace(/_/g, " ")}</Badge>
                    </div>
                    <div className="flex items-center gap-3">
                      <span className="text-[11px] text-[#64748B] whitespace-nowrap">
                        {formatTimestamp(ev.received_at)}
                      </span>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          setExpanded((prev) => ({ ...prev, [ev.event_id]: !prev[ev.event_id] }))
                        }
                        aria-label="Toggle event details"
                      >
                        {isOpen ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
                      </Button>
                    </div>
                  </div>

                  {ev.failure_reason && (
                    <p className="text-xs text-[#DC2626] flex items-center gap-1.5">
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                      {ev.failure_reason}
                    </p>
                  )}

                  <div className="flex items-center gap-4 flex-wrap text-[11px]">
                    {ev.incident_id && (
                      <span className="font-mono text-[#64748B]">
                        Incident {shortId(ev.incident_id)}
                      </span>
                    )}
                    {ev.investigation_id && (
                      <Link
                        to={`/investigations/${ev.investigation_id}`}
                        className="font-mono text-[#2563EB] hover:underline font-medium"
                      >
                        Open Investigation {shortId(ev.investigation_id)}
                      </Link>
                    )}
                  </div>

                  {isOpen && (
                    <pre className="rounded-lg border border-[#E2E8F0] bg-white p-3 text-[11px] font-mono text-[#334155] overflow-x-auto">
                      {JSON.stringify(ev.summary ?? {}, null, 2)}
                    </pre>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Card>
    </div>
  );
}
