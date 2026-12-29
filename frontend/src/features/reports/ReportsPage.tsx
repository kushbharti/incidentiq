import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Copy, FileText, Printer } from "lucide-react";
import { Button, Card, Skeleton } from "../../components/ui/primitives";
import { EmptyState, ErrorState } from "../../components/feedback/States";
import { useToast } from "../../components/feedback/Toast";
import { useAuth } from "../../lib/auth";
import { copyToClipboard, formatTimestamp, shortId } from "../../lib/utils";
import { ConfidenceBadge, OutcomeBadge, StatusBadge } from "../shared/badges";

export function ReportsPage() {
  const { api, settings } = useAuth();
  const { notify } = useToast();
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const invQuery = useQuery({
    queryKey: ["investigations", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.listInvestigations(undefined, 100, signal),
  });

  const incQuery = useQuery({
    queryKey: ["incidents", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.listIncidents(100, signal),
  });

  const incidentById = useMemo(() => {
    const map = new Map<string, { service: string; repo: string | null }>();
    for (const inc of incQuery.data?.items ?? []) {
      map.set(inc.incident_id, { service: inc.service, repo: inc.repo });
    }
    return map;
  }, [incQuery.data]);

  const withReports = useMemo(
    () => (invQuery.data ?? []).filter((i) => i.final_report || i.report),
    [invQuery.data],
  );
  const current = withReports.find((r) => r.investigation_id === selectedId) ?? withReports[0];
  const currentMeta = current ? incidentById.get(current.incident_id) : undefined;
  const report = current?.final_report ?? current?.report ?? null;

  const handleCopyMarkdown = async () => {
    if (!current || !report) return;
    const md = [
      `# IncidentIQ Report — ${shortId(current.investigation_id)}`,
      `Status: ${current.status} | Outcome: ${report.outcome} | Confidence: ${report.confidence}`,
      "",
      "## Summary",
      report.summary,
      "",
      "## Proposed Root Cause",
      report.proposed_root_cause ?? "Inconclusive",
      "",
      "## Suggested Next Step",
      report.suggested_next_step,
      "",
      "## Evidence",
      ...report.evidence_items.map((e) => `- [${e.id}] (${e.source}) ${e.artifact}: ${e.summary}`),
    ].join("\n");
    const ok = await copyToClipboard(md);
    notify(ok ? "success" : "error", ok ? "Report copied as Markdown." : "Clipboard copy failed.");
  };

  if (invQuery.isLoading) {
    return <Skeleton className="h-96 w-full" />;
  }
  if (invQuery.isError) {
    return <ErrorState message={invQuery.error.message} onRetry={() => void invQuery.refetch()} />;
  }
  if (withReports.length === 0) {
    return (
      <Card>
        <EmptyState
          icon={<FileText className="w-5 h-5" />}
          title="No reports generated yet."
          description="Complete an investigation to read and print its evidence-backed report here."
        />
      </Card>
    );
  }

  return (
    <div className="grid grid-cols-1 lg:grid-cols-4 gap-5 items-start">
      <Card className="p-2 space-y-1 no-print">
        <p className="px-2.5 py-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#64748B]">
          Reports ({withReports.length})
        </p>
        {withReports.map((item) => {
          const meta = incidentById.get(item.incident_id);
          return (
            <button
              key={item.investigation_id}
              type="button"
              onClick={() => setSelectedId(item.investigation_id)}
              className={`w-full text-left px-3 py-2.5 rounded-lg transition-colors cursor-pointer ${
                item.investigation_id === current?.investigation_id
                  ? "bg-blue-50 border border-blue-200 text-[#2563EB]"
                  : "hover:bg-slate-50 text-[#0F172A]"
              }`}
            >
              <p className="text-xs font-semibold truncate">{meta?.service ?? shortId(item.investigation_id)}</p>
              <p className="font-mono text-[10px] text-[#64748B] truncate mt-0.5">
                {shortId(item.investigation_id)} · {formatTimestamp(item.updated_at)}
              </p>
            </button>
          );
        })}
      </Card>

      {current && report && (
        <Card className="lg:col-span-3 p-6 sm:p-8 space-y-6">
          <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4 border-b border-[#E2E8F0] pb-5">
            <div>
              <div className="flex items-center gap-2 flex-wrap mb-2">
                <StatusBadge status={current.status} />
                <OutcomeBadge outcome={report.outcome} />
                <ConfidenceBadge confidence={report.confidence} />
              </div>
              <h2 className="text-xl font-bold text-[#0F172A]">
                {currentMeta?.service ? `${currentMeta.service} — ` : "Report "}
                <span className="font-mono">{shortId(current.investigation_id)}</span>
              </h2>
              <p className="text-xs text-[#64748B] mt-1">
                {currentMeta?.repo ? `${currentMeta.repo} · ` : ""}
                Updated {formatTimestamp(current.updated_at)}
                {current.reviewer_id ? ` · Reviewed by ${current.reviewer_id}` : ""}
              </p>
            </div>
            <div className="flex gap-2 no-print">
              <Button variant="outline" size="sm" onClick={() => void handleCopyMarkdown()}>
                <Copy className="w-3.5 h-3.5" /> Copy Markdown
              </Button>
              <Button variant="outline" size="sm" onClick={() => window.print()}>
                <Printer className="w-3.5 h-3.5" /> Print
              </Button>
            </div>
          </div>

          <section className="space-y-1.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[#64748B]">Summary</h3>
            <p className="text-sm text-[#334155] leading-relaxed">{report.summary}</p>
          </section>

          <section className="space-y-1.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[#64748B]">
              Root-Cause Finding
            </h3>
            <p className="text-sm font-medium text-[#0F172A]">
              {report.proposed_root_cause ?? "Inconclusive — evidence did not uniquely confirm a single root cause."}
            </p>
          </section>

          {report.timeline.length > 0 && (
            <section className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-[#64748B]">Timeline</h3>
              <ul className="space-y-1.5 text-sm text-[#334155] list-disc pl-5">
                {report.timeline.map((line, i) => (
                  <li key={i}>{line}</li>
                ))}
              </ul>
            </section>
          )}

          <section className="space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[#64748B]">
              Evidence References ({report.evidence_items.length})
            </h3>
            {report.evidence_items.length === 0 ? (
              <p className="text-sm text-[#64748B]">No tool evidence recorded.</p>
            ) : (
              <div className="space-y-2">
                {report.evidence_items.map((ev) => (
                  <div key={ev.id} className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 text-xs">
                    <span className="font-mono font-bold text-[#0F172A]">{ev.id}</span>{" "}
                    <span className="text-[#64748B] font-mono">({ev.source} · {ev.artifact})</span>
                    <p className="text-[#334155] mt-1">{ev.summary}</p>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="space-y-1.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[#64748B]">
              Recommendations
            </h3>
            <p className="text-sm text-[#334155] leading-relaxed">{report.suggested_next_step}</p>
          </section>
        </Card>
      )}
    </div>
  );
}
