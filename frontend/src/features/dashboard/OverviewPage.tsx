import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  HelpCircle,
  PlusCircle,
  Search,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { Badge, Button, Card, Input, Select, Skeleton } from "../../components/ui/primitives";
import { EmptyState, ErrorState } from "../../components/feedback/States";
import { useAuth } from "../../lib/auth";
import { formatRelativeTime, shortId } from "../../lib/utils";
import { OutcomeBadge, StatusBadge } from "../shared/badges";

export function OverviewPage() {
  const { api, settings } = useAuth();
  const navigate = useNavigate();
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");

  const invQuery = useQuery({
    queryKey: ["investigations", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.listInvestigations(undefined, 100, signal),
    refetchInterval: (q) =>
      q.state.data?.some((i) => i.status === "running" || i.status === "queued") ? 3_000 : false,
  });

  const incQuery = useQuery({
    queryKey: ["incidents", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.listIncidents(100, signal),
  });

  const eventsQuery = useQuery({
    queryKey: ["incoming-events", settings.apiBaseUrl, "overview"],
    queryFn: ({ signal }) => api.listIncomingEvents({ limit: 5 }, signal),
  });

  const auditQuery = useQuery({
    queryKey: ["audit-global", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.listRecentAudit(6, signal),
  });

  const integrationsQuery = useQuery({
    queryKey: ["integrations-status", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.getIntegrationsStatus(signal),
  });

  const incidentById = useMemo(() => {
    const map = new Map<string, { service: string; repo: string | null; source: string }>();
    for (const inc of incQuery.data?.items ?? []) {
      map.set(inc.incident_id, { service: inc.service, repo: inc.repo, source: inc.source });
    }
    return map;
  }, [incQuery.data]);

  const rows = invQuery.data ?? [];
  const metrics = useMemo(
    () => ({
      total: rows.length,
      active: rows.filter((r) => r.status === "running" || r.status === "queued").length,
      awaiting: rows.filter((r) => r.status === "awaiting_approval").length,
      completed: rows.filter((r) => r.outcome === "completed").length,
      inconclusive: rows.filter((r) => r.outcome === "inconclusive").length,
      failed: rows.filter((r) => r.outcome === "failed").length,
    }),
    [rows],
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return rows
      .filter((row) => statusFilter === "all" || row.status === statusFilter)
      .filter((row) => {
        if (!q) return true;
        const inc = incidentById.get(row.incident_id);
        return (
          row.investigation_id.toLowerCase().includes(q) ||
          (inc?.service.toLowerCase().includes(q) ?? false) ||
          (inc?.repo?.toLowerCase().includes(q) ?? false) ||
          (row.report?.summary.toLowerCase().includes(q) ?? false)
        );
      })
      .slice(0, 8);
  }, [rows, statusFilter, search, incidentById]);

  const kpis = [
    { label: "Total Investigations", value: metrics.total, icon: ShieldCheck, color: "text-[#2563EB] bg-blue-50" },
    { label: "Active", value: metrics.active, icon: Activity, color: "text-[#7C3AED] bg-violet-50" },
    { label: "Awaiting Approval", value: metrics.awaiting, icon: Clock, color: "text-[#D97706] bg-amber-50" },
    { label: "Completed", value: metrics.completed, icon: CheckCircle2, color: "text-[#059669] bg-emerald-50" },
    { label: "Inconclusive", value: metrics.inconclusive, icon: HelpCircle, color: "text-slate-600 bg-slate-100" },
    { label: "Failed", value: metrics.failed, icon: XCircle, color: "text-[#DC2626] bg-red-50" },
  ];

  return (
    <div className="space-y-6">
      {/* Subtle White-First Hero */}
      <section className="relative overflow-hidden rounded-2xl border border-[#E2E8F0] bg-white p-6 sm:p-8 shadow-[0_1px_3px_rgba(15,23,42,0.04)]">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -top-24 -right-24 h-72 w-72 rounded-full bg-gradient-to-br from-[#2563EB]/12 via-[#7C3AED]/10 to-transparent blur-3xl"
        />
        <div className="relative max-w-2xl">
          <p className="inline-flex items-center gap-1.5 rounded-full bg-blue-50 border border-blue-200/80 px-3 py-1 text-xs font-semibold text-[#2563EB] mb-3">
            <AlertTriangle className="w-3.5 h-3.5" /> Evidence-Driven Incident Triage
          </p>
          <h2 className="text-2xl sm:text-3xl font-bold tracking-tight text-[#0F172A] leading-tight">
            Understand incidents. Find the evidence. Resolve with confidence.
          </h2>
          <p className="text-sm sm:text-[15px] text-[#64748B] mt-2.5 leading-relaxed">
            IncidentIQ investigates CI failures and production errors across logs, GitHub commits,
            observability tools, and runbooks — pausing for authorized human approval before
            publishing any report.
          </p>
          <div className="flex flex-wrap gap-3 mt-5">
            <Button variant="primary" size="lg" onClick={() => navigate("/investigations/new")}>
              <PlusCircle className="w-4 h-4" /> New Investigation
            </Button>
            <Button variant="outline" size="lg" onClick={() => navigate("/investigations")}>
              View Investigations <ArrowRight className="w-4 h-4" />
            </Button>
          </div>
        </div>
      </section>

      {invQuery.isError && (
        <ErrorState
          title="Could not load investigations"
          message={invQuery.error.message}
          onRetry={() => void invQuery.refetch()}
        />
      )}

      {/* KPI Summary Cards */}
      <section className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3.5" aria-label="Investigation metrics">
        {invQuery.isLoading
          ? kpis.map((k) => (
              <Card key={k.label} className="p-4 space-y-3">
                <Skeleton className="h-4 w-20" />
                <Skeleton className="h-7 w-12" />
              </Card>
            ))
          : kpis.map((k) => {
              const Icon = k.icon;
              return (
                <Card
                  key={k.label}
                  className="p-4 transition-all duration-150 hover:shadow-md hover:border-[#CBD5E1]"
                >
                  <div className="flex items-center justify-between gap-2 mb-2.5">
                    <span className="text-xs font-medium text-[#64748B] leading-tight">
                      {k.label}
                    </span>
                    <span className={`w-7 h-7 rounded-lg flex items-center justify-center shrink-0 ${k.color}`}>
                      <Icon className="w-3.5 h-3.5" />
                    </span>
                  </div>
                  <p className="text-2xl font-bold tracking-tight text-[#0F172A]">{k.value}</p>
                </Card>
              );
            })}
      </section>

      {/* Real Status Distribution + Integration Health */}
      <section className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card className="p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-[#0F172A]">Investigation Status Distribution</h3>
            <span className="text-xs text-[#64748B]">{rows.length} total</span>
          </div>
          {rows.length === 0 ? (
            <p className="text-xs text-[#64748B] py-4">No investigations recorded yet.</p>
          ) : (
            <div className="space-y-2.5">
              {[
                { label: "Awaiting Approval", count: metrics.awaiting, color: "bg-[#D97706]" },
                { label: "Completed", count: metrics.completed, color: "bg-[#059669]" },
                { label: "Inconclusive", count: metrics.inconclusive, color: "bg-slate-400" },
                { label: "Failed", count: metrics.failed, color: "bg-[#DC2626]" },
                { label: "Active", count: metrics.active, color: "bg-[#7C3AED]" },
              ].map((bar) => {
                const pct = rows.length > 0 ? Math.round((bar.count / rows.length) * 100) : 0;
                return (
                  <div key={bar.label} className="space-y-1">
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-[#334155] font-medium">{bar.label}</span>
                      <span className="font-mono text-[#64748B]">
                        {bar.count} ({pct}%)
                      </span>
                    </div>
                    <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                      <div className={`h-full rounded-full ${bar.color}`} style={{ width: `${pct}%` }} />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </Card>

        <Card className="p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-[#0F172A]">Integration Health</h3>
            <Link to="/integrations" className="text-xs font-medium text-[#2563EB] hover:underline">
              Manage
            </Link>
          </div>
          {integrationsQuery.isLoading ? (
            <div className="space-y-2">
              {[1, 2, 3].map((i) => (
                <Skeleton key={i} className="h-8 w-full" />
              ))}
            </div>
          ) : (
            <div className="space-y-2">
              {(integrationsQuery.data ?? []).map((item) => (
                <div
                  key={item.key}
                  className="flex items-center justify-between gap-2 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-xs"
                >
                  <span className="font-medium text-[#0F172A] truncate">{item.name}</span>
                  <Badge
                    tone={
                      item.status === "connected"
                        ? "success"
                        : item.status === "configured"
                          ? "blue"
                          : item.status === "degraded"
                            ? "warning"
                            : item.status === "disconnected"
                              ? "danger"
                              : "neutral"
                    }
                  >
                    {item.status}
                  </Badge>
                </div>
              ))}
            </div>
          )}
        </Card>
      </section>

      {/* Recent Incoming Events + Recent Activity */}
      <section className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card className="p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-[#0F172A]">Recent Incoming Events</h3>
            <Link to="/events" className="text-xs font-medium text-[#2563EB] hover:underline">
              View all
            </Link>
          </div>
          {(eventsQuery.data ?? []).length === 0 ? (
            <p className="text-xs text-[#64748B] py-4">No incoming events yet.</p>
          ) : (
            <ul className="space-y-2">
              {(eventsQuery.data ?? []).slice(0, 5).map((ev) => (
                <li
                  key={ev.event_id}
                  className="flex items-center justify-between gap-2 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-xs"
                >
                  <div className="min-w-0">
                    <p className="font-mono font-semibold text-[#0F172A] truncate">
                      {ev.event_type} · {ev.repo_or_service}
                    </p>
                    <p className="text-[11px] text-[#64748B]">{formatRelativeTime(ev.received_at)}</p>
                  </div>
                  <Badge
                    tone={
                      ev.processing_status === "processed"
                        ? "success"
                        : ev.processing_status === "failed"
                          ? "danger"
                          : ev.processing_status === "duplicate"
                            ? "warning"
                            : ev.processing_status === "queued"
                              ? "violet"
                              : "neutral"
                    }
                  >
                    {ev.processing_status}
                  </Badge>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card className="p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-[#0F172A]">Recent Activity</h3>
            <Link to="/activity" className="text-xs font-medium text-[#2563EB] hover:underline">
              Audit log
            </Link>
          </div>
          {(auditQuery.data ?? []).length === 0 ? (
            <p className="text-xs text-[#64748B] py-4">No audit events recorded yet.</p>
          ) : (
            <ul className="space-y-2">
              {(auditQuery.data ?? []).slice(0, 5).map((ev) => (
                <li
                  key={ev.id}
                  className="flex items-center justify-between gap-2 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-xs"
                >
                  <div className="min-w-0">
                    <p className="font-mono font-semibold text-[#0F172A] truncate">{ev.event_type}</p>
                    <p className="text-[11px] text-[#64748B]">
                      {ev.actor} · {formatRelativeTime(ev.created_at)}
                    </p>
                  </div>
                  {ev.investigation_id && (
                    <Link
                      to={`/investigations/${ev.investigation_id}`}
                      className="font-mono text-[11px] text-[#2563EB] hover:underline shrink-0"
                    >
                      {shortId(ev.investigation_id)}
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
      </section>

      {/* Recent Investigations */}
      <Card className="overflow-hidden">
        <div className="p-4 sm:p-5 border-b border-[#E2E8F0] flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <h3 className="text-base font-semibold text-[#0F172A]">Recent Investigations</h3>
            <p className="text-xs text-[#64748B] mt-0.5">
              Live data persisted in your backend database.
            </p>
          </div>
          <div className="flex flex-col sm:flex-row gap-2 w-full sm:w-auto">
            <div className="relative flex-1 sm:w-56">
              <Search className="w-3.5 h-3.5 text-[#94A3B8] absolute left-3 top-1/2 -translate-y-1/2" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search ID, repo, service…"
                className="pl-8 h-9 text-xs"
                aria-label="Search recent investigations"
              />
            </div>
            <Select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="h-9 text-xs sm:w-44"
              aria-label="Filter by status"
            >
              <option value="all">All statuses</option>
              <option value="queued">Queued</option>
              <option value="running">Running</option>
              <option value="awaiting_approval">Awaiting approval</option>
              <option value="approved">Approved</option>
              <option value="edited">Edited</option>
              <option value="published">Published</option>
              <option value="rejected">Rejected</option>
              <option value="inconclusive">Inconclusive</option>
              <option value="failed">Failed</option>
            </Select>
          </div>
        </div>

        {invQuery.isLoading ? (
          <div className="p-5 space-y-3">
            {[1, 2, 3].map((idx) => (
              <Skeleton key={idx} className="h-12 w-full" />
            ))}
          </div>
        ) : filtered.length === 0 ? (
          <EmptyState
            icon={<ShieldCheck className="w-5 h-5" />}
            title={rows.length === 0 ? "No investigations yet." : "No matching investigations."}
            description={
              rows.length === 0
                ? "Start your first investigation to explore evidence-backed root-cause analysis."
                : "Adjust your search or status filter to view other runs."
            }
            action={
              rows.length === 0 && (
                <Button variant="primary" size="sm" onClick={() => navigate("/investigations/new")}>
                  <PlusCircle className="w-3.5 h-3.5" /> Start First Investigation
                </Button>
              )
            }
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-sm">
              <thead>
                <tr className="bg-[#F8FAFC] border-b border-[#E2E8F0] text-[11px] font-semibold uppercase tracking-wider text-[#64748B]">
                  <th className="py-3 px-4">ID</th>
                  <th className="py-3 px-4">Service / Repo</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-4">Outcome</th>
                  <th className="py-3 px-4">Updated</th>
                  <th className="py-3 px-4 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {filtered.map((row) => {
                  const meta = incidentById.get(row.incident_id);
                  return (
                    <tr
                      key={row.investigation_id}
                      className="hover:bg-[#F8FAFC] transition-colors"
                    >
                      <td className="py-3 px-4 font-mono text-xs font-medium text-[#2563EB]">
                        {shortId(row.investigation_id)}
                      </td>
                      <td className="py-3 px-4">
                        <p className="text-sm font-medium text-[#0F172A]">
                          {meta?.service ?? "service"}
                        </p>
                        {meta?.repo && (
                          <p className="font-mono text-[11px] text-[#64748B]">{meta.repo}</p>
                        )}
                      </td>
                      <td className="py-3 px-4">
                        <StatusBadge status={row.status} />
                      </td>
                      <td className="py-3 px-4">
                        <OutcomeBadge outcome={row.outcome} />
                      </td>
                      <td className="py-3 px-4 text-xs text-[#64748B] whitespace-nowrap">
                        {formatRelativeTime(row.updated_at)}
                      </td>
                      <td className="py-3 px-4 text-right">
                        <Link
                          to={`/investigations/${row.investigation_id}`}
                          className="inline-flex items-center gap-1 text-xs font-medium text-[#2563EB] hover:underline"
                        >
                          View details <ArrowRight className="w-3 h-3" />
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
