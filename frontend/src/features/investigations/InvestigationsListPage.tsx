import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  ArrowUpDown,
  PlusCircle,
  RotateCcw,
  Search,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { Button, Card, Input, Modal, Select, Skeleton } from "../../components/ui/primitives";
import { EmptyState, ErrorState } from "../../components/feedback/States";
import { useToast } from "../../components/feedback/Toast";
import { ApiError } from "../../lib/api/client";
import { useAuth } from "../../lib/auth";
import { formatTimestamp, shortId } from "../../lib/utils";
import { ConfidenceBadge, OutcomeBadge, StatusBadge } from "../shared/badges";

const PAGE_SIZE = 10;

export function InvestigationsListPage() {
  const { api, settings } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [sortDesc, setSortDesc] = useState(true);
  const [page, setPage] = useState(1);
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null);
  const [rerunningId, setRerunningId] = useState<string | null>(null);

  const deleteMutation = useMutation({
    mutationFn: (invId: string) => api.deleteInvestigation(invId),
    onSuccess: async (_, deletedId) => {
      setPendingDeleteId(null);
      queryClient.removeQueries({ queryKey: ["investigation", settings.apiBaseUrl, deletedId] });
      queryClient.removeQueries({ queryKey: ["audit", settings.apiBaseUrl, deletedId] });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["investigations"] }),
        queryClient.invalidateQueries({ queryKey: ["incidents"] }),
        queryClient.invalidateQueries({ queryKey: ["audit-global"] }),
      ]);
      notify("success", "Investigation and related activity deleted.");
    },
    onError: (err) => {
      notify("error", "Delete failed", err instanceof ApiError ? err.message : "Failed to delete.");
    },
  });

  const rerunMutation = useMutation({
    mutationFn: ({ incidentId }: { investigationId: string; incidentId: string }) =>
      api.startInvestigation(incidentId),
    onMutate: ({ investigationId }) => setRerunningId(investigationId),
    onSettled: () => setRerunningId(null),
    onSuccess: async (fresh) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["investigations"] }),
        queryClient.invalidateQueries({ queryKey: ["audit-global"] }),
      ]);
      notify(
        "success",
        "Investigation re-run completed.",
        `New ID: ${fresh.investigation_id.slice(0, 8)}…`,
      );
      navigate(`/investigations/${fresh.investigation_id}`);
    },
    onError: (err) => {
      notify("error", "Re-run failed", err instanceof ApiError ? err.message : "Failed to re-run.");
    },
  });

  const invQuery = useQuery({
    queryKey: ["investigations", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.listInvestigations(undefined, 100, signal),
  });

  const incQuery = useQuery({
    queryKey: ["incidents", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.listIncidents(100, signal),
  });

  const incidentById = useMemo(() => {
    const map = new Map<string, { service: string; repo: string | null; source: string }>();
    for (const inc of incQuery.data?.items ?? []) {
      map.set(inc.incident_id, { service: inc.service, repo: inc.repo, source: inc.source });
    }
    return map;
  }, [incQuery.data]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = (invQuery.data ?? [])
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
      });
    list.sort((a, b) => {
      const diff = new Date(a.updated_at).getTime() - new Date(b.updated_at).getTime();
      return sortDesc ? -diff : diff;
    });
    return list;
  }, [invQuery.data, statusFilter, search, sortDesc, incidentById]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const paged = filtered.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-[#0F172A]">Investigations</h2>
          <p className="text-sm text-[#64748B]">
            Search, filter, and review all evidence-backed triage runs.
          </p>
        </div>
        <Button variant="primary" onClick={() => navigate("/investigations/new")}>
          <PlusCircle className="w-4 h-4" /> New Investigation
        </Button>
      </div>

      {invQuery.isError && (
        <ErrorState message={invQuery.error.message} onRetry={() => void invQuery.refetch()} />
      )}

      <Card className="overflow-hidden">
        <div className="p-4 border-b border-[#E2E8F0] flex flex-col sm:flex-row gap-2.5">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-[#94A3B8] absolute left-3 top-1/2 -translate-y-1/2" />
            <Input
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Search by ID, service, repo, or report summary…"
              className="pl-9"
              aria-label="Search investigations"
            />
          </div>
          <Select
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
            className="sm:w-48"
            aria-label="Filter investigations by status"
          >
            <option value="all">All statuses</option>
            <option value="queued">Queued</option>
            <option value="running">Running</option>
            <option value="awaiting_approval">Awaiting approval</option>
            <option value="published">Published</option>
            <option value="approved">Approved</option>
            <option value="edited">Edited</option>
            <option value="rejected">Rejected</option>
            <option value="inconclusive">Inconclusive</option>
            <option value="failed">Failed</option>
          </Select>
          <Button variant="outline" onClick={() => setSortDesc((prev) => !prev)}>
            <ArrowUpDown className="w-3.5 h-3.5" /> {sortDesc ? "Newest" : "Oldest"}
          </Button>
        </div>

        {invQuery.isLoading ? (
          <div className="p-5 space-y-3">
            {[1, 2, 3, 4].map((i) => (
              <Skeleton key={i} className="h-12 w-full" />
            ))}
          </div>
        ) : paged.length === 0 ? (
          <EmptyState
            icon={<ShieldCheck className="w-5 h-5" />}
            title="No investigations found"
            description="Submit a new incident or adjust your active filters."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-sm">
              <thead>
                <tr className="bg-[#F8FAFC] border-b border-[#E2E8F0] text-[11px] font-semibold uppercase tracking-wider text-[#64748B]">
                  <th className="py-3 px-4">ID</th>
                  <th className="py-3 px-4">Service / Repo</th>
                  <th className="py-3 px-4">Type</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-4">Outcome</th>
                  <th className="py-3 px-4">Confidence</th>
                  <th className="py-3 px-4">Created</th>
                  <th className="py-3 px-4 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {paged.map((row) => {
                  const inc = incidentById.get(row.incident_id);
                  return (
                    <tr key={row.investigation_id} className="hover:bg-[#F8FAFC] transition-colors">
                      <td className="py-3 px-4 font-mono text-xs text-[#2563EB] font-medium">
                        {shortId(row.investigation_id)}
                      </td>
                      <td className="py-3 px-4">
                        <p className="font-medium text-[#0F172A]">{inc?.service ?? "service"}</p>
                        {inc?.repo && (
                          <p className="font-mono text-[11px] text-[#64748B]">{inc.repo}</p>
                        )}
                      </td>
                      <td className="py-3 px-4 text-xs text-[#64748B] capitalize">
                        {(inc?.source ?? "manual").replace(/_/g, " ")}
                      </td>
                      <td className="py-3 px-4">
                        <StatusBadge status={row.status} />
                      </td>
                      <td className="py-3 px-4">
                        <OutcomeBadge outcome={row.outcome} />
                      </td>
                      <td className="py-3 px-4">
                        <ConfidenceBadge confidence={row.confidence} />
                      </td>
                      <td className="py-3 px-4 text-xs text-[#64748B] whitespace-nowrap">
                        {formatTimestamp(row.created_at)}
                      </td>
                      <td className="py-3 px-4 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-2">
                          <Link
                            to={`/investigations/${row.investigation_id}`}
                            className="inline-flex items-center gap-1 text-xs font-medium text-[#2563EB] hover:underline"
                          >
                            Open <ArrowRight className="w-3 h-3" />
                          </Link>
                          <Button
                            size="sm"
                            variant="ghost"
                            aria-label={`Rerun investigation ${shortId(row.investigation_id)}`}
                            title="Rerun investigation"
                            disabled={rerunMutation.isPending || deleteMutation.isPending}
                            onClick={() =>
                              rerunMutation.mutate({
                                investigationId: row.investigation_id,
                                incidentId: row.incident_id,
                              })
                            }
                          >
                            <RotateCcw
                              className={`w-3.5 h-3.5 ${rerunningId === row.investigation_id ? "iq-loader-spin" : ""}`}
                            />
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            aria-label={`Delete investigation ${shortId(row.investigation_id)}`}
                            title="Delete investigation"
                            disabled={deleteMutation.isPending}
                            onClick={() => setPendingDeleteId(row.investigation_id)}
                            className="text-[#DC2626] hover:bg-red-50 hover:text-[#B91C1C]"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {totalPages > 1 && (
          <div className="px-4 py-3 border-t border-[#E2E8F0] flex items-center justify-between text-xs text-[#64748B]">
            <span>
              Page {safePage} of {totalPages} ({filtered.length} total)
            </span>
            <div className="flex gap-2">
              <Button
                size="sm"
                variant="outline"
                disabled={safePage <= 1}
                onClick={() => setPage((p) => p - 1)}
              >
                Previous
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={safePage >= totalPages}
                onClick={() => setPage((p) => p + 1)}
              >
                Next
              </Button>
            </div>
          </div>
        )}
      </Card>

      <Modal
        open={pendingDeleteId !== null}
        onClose={() => setPendingDeleteId(null)}
        title="Delete Investigation?"
        description="This removes this investigation run, its approvals, and its related activity log entries. The underlying incident remains preserved."
      >
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="outline" onClick={() => setPendingDeleteId(null)}>
            Cancel
          </Button>
          <Button
            variant="danger"
            disabled={deleteMutation.isPending || !pendingDeleteId}
            onClick={() => pendingDeleteId && deleteMutation.mutate(pendingDeleteId)}
          >
            <Trash2 className="w-3.5 h-3.5" />
            {deleteMutation.isPending ? "Deleting…" : "Confirm Delete"}
          </Button>
        </div>
      </Modal>
    </div>
  );
}
