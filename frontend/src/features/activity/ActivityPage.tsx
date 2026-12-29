import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Activity, RefreshCw } from "lucide-react";
import { Badge, Button, Card, Skeleton } from "../../components/ui/primitives";
import { EmptyState, ErrorState } from "../../components/feedback/States";
import { useAuth } from "../../lib/auth";
import { formatTimestamp, shortId } from "../../lib/utils";

export function ActivityPage() {
  const { api, settings } = useAuth();
  const auditQuery = useQuery({
    queryKey: ["audit-global", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.listRecentAudit(100, signal),
  });

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-[#0F172A]">Activity &amp; Audit Log</h2>
          <p className="text-sm text-[#64748B]">
            Audit trail across active investigations, approvals, and publications. Deleting an
            investigation removes its related entries here.
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={auditQuery.isFetching}
          onClick={() => void auditQuery.refetch()}
        >
          <RefreshCw className={`w-3.5 h-3.5 ${auditQuery.isFetching ? "iq-loader-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {auditQuery.isError && (
        <ErrorState message={auditQuery.error.message} onRetry={() => void auditQuery.refetch()} />
      )}

      <Card className="p-5">
        {auditQuery.isLoading ? (
          <div className="space-y-3">
            {[1, 2, 3, 4].map((i) => (
              <Skeleton key={i} className="h-14 w-full" />
            ))}
          </div>
        ) : (auditQuery.data ?? []).length === 0 ? (
          <EmptyState
            icon={<Activity className="w-5 h-5" />}
            title="No audit activity recorded yet."
            description="Events will appear here as incidents are investigated and reviewed."
          />
        ) : (
          <ol className="space-y-3.5 border-l-2 border-[#E2E8F0] pl-5">
            {(auditQuery.data ?? []).map((ev) => {
              const detailEntries = Object.entries(ev.details ?? {}).filter(
                ([, val]) => val !== null && val !== undefined && String(val).trim() !== "",
              );
              return (
                <li key={ev.id} className="relative">
                  <span className="absolute -left-[25px] top-1.5 w-3 h-3 rounded-full bg-gradient-to-br from-[#2563EB] to-[#7C3AED] ring-2 ring-white" />
                  <div className="rounded-xl border border-[#E2E8F0] bg-[#F8FAFC] p-3.5 space-y-2">
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <div className="flex items-center gap-2 flex-wrap">
                        <code className="font-mono text-xs font-semibold text-[#0F172A]">
                          {ev.event_type}
                        </code>
                        <Badge tone="neutral">{ev.actor}</Badge>
                      </div>
                      <span className="text-[11px] text-[#64748B]">
                        {formatTimestamp(ev.created_at)}
                      </span>
                    </div>
                    {detailEntries.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {detailEntries.slice(0, 6).map(([key, val]) => (
                          <span
                            key={key}
                            className="inline-flex items-center rounded-md bg-white border border-[#E2E8F0] px-2 py-0.5 text-[11px] font-mono text-[#334155]"
                          >
                            <span className="text-[#64748B] mr-1">{key}:</span>
                            {typeof val === "object" ? JSON.stringify(val) : String(val)}
                          </span>
                        ))}
                      </div>
                    )}
                    <div className="flex items-center gap-3 flex-wrap">
                      {ev.investigation_id && (
                        <Link
                          to={`/investigations/${ev.investigation_id}`}
                          className="inline-block font-mono text-[11px] text-[#2563EB] hover:underline"
                        >
                          Investigation {shortId(ev.investigation_id)}
                        </Link>
                      )}
                      {ev.incident_id && (
                        <span className="font-mono text-[11px] text-[#64748B]">
                          Incident {shortId(ev.incident_id)}
                        </span>
                      )}
                    </div>
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </Card>
    </div>
  );
}
