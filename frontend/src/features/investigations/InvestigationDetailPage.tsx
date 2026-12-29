import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Edit3,
  FileSearch,
  HelpCircle,
  History,
  RotateCcw,
  ShieldCheck,
  Terminal,
  Trash2,
  Wrench,
  XCircle,
} from "lucide-react";
import { Badge, Button, Card, Input, Modal, Skeleton, Textarea } from "../../components/ui/primitives";
import { ErrorState } from "../../components/feedback/States";
import { SignalLoader } from "../../components/feedback/SignalLoader";
import { useToast } from "../../components/feedback/Toast";
import { ApiError } from "../../lib/api/client";
import { useAuth } from "../../lib/auth";
import { cn, formatTimestamp, shortId } from "../../lib/utils";
import type { ApprovalDecisionPayload, EvidenceItem } from "../../types/api";
import { ConfidenceBadge, OutcomeBadge, SourceBadge, StatusBadge } from "../shared/badges";

function evidenceDisposition(item: EvidenceItem): "supporting" | "contradictory" | "unverified" {
  if (item.supports.length > 0 && item.refutes.length === 0) return "supporting";
  if (item.refutes.length > 0) return "contradictory";
  return "unverified";
}

function buildStages(trace: string[], status: string) {
  const has = (prefix: string) => trace.some((line) => line.startsWith(prefix));
  return [
    { label: "Received", done: has("ingest:") || trace.length > 0 },
    { label: "Extracted", done: has("triage:") },
    { label: "Docs Retrieved", done: has("retrieve:") },
    { label: "Hypothesized", done: has("hypothesize:") },
    { label: "Verified", done: has("verify:") || has("update_ledger:") },
    { label: "Report Drafted", done: has("draft_report:") },
    {
      label: status === "published" ? "Published" : "Approval",
      done: status === "published" || status === "approved" || status === "edited",
      active: status === "awaiting_approval",
    },
  ];
}

export function InvestigationDetailPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { api, settings } = useAuth();
  const { notify } = useToast();

  const [expandedEv, setExpandedEv] = useState<Record<string, boolean>>({});
  const [showTrace, setShowTrace] = useState(false);

  const [confirmApproveOpen, setConfirmApproveOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [rejectOpen, setRejectOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);

  const [feedback, setFeedback] = useState("");
  const [editSummary, setEditSummary] = useState("");
  const [editRootCause, setEditRootCause] = useState("");
  const [editNextStep, setEditNextStep] = useState("");
  const [actionError, setActionError] = useState<{ status?: number; message: string } | null>(null);

  const invQuery = useQuery({
    queryKey: ["investigation", settings.apiBaseUrl, id],
    queryFn: ({ signal }) => api.getInvestigation(id, signal),
    enabled: Boolean(id),
    refetchInterval: (q) =>
      q.state.data && (q.state.data.status === "running" || q.state.data.status === "queued")
        ? 3_000
        : false,
  });

  const incidentQuery = useQuery({
    queryKey: ["incident", settings.apiBaseUrl, invQuery.data?.incident_id],
    queryFn: ({ signal }) => api.getIncident(invQuery.data!.incident_id, signal),
    enabled: Boolean(invQuery.data?.incident_id),
  });

  const auditQuery = useQuery({
    queryKey: ["audit", settings.apiBaseUrl, id],
    queryFn: ({ signal }) => api.getInvestigationAudit(id, signal),
    enabled: Boolean(id),
  });

  const investigation = invQuery.data;
  const activeReport = investigation?.final_report ?? investigation?.report ?? null;

  useEffect(() => {
    if (activeReport) {
      setEditSummary(activeReport.summary);
      setEditRootCause(activeReport.proposed_root_cause ?? "");
      setEditNextStep(activeReport.suggested_next_step);
    }
  }, [activeReport?.summary, activeReport?.proposed_root_cause, activeReport?.suggested_next_step]);

  const decisionMutation = useMutation({
    mutationFn: ({
      payload,
      idemKey,
    }: {
      payload: ApprovalDecisionPayload;
      idemKey: string;
    }) => api.submitDecision(id, payload, idemKey),
    onSuccess: async (resp) => {
      setActionError(null);
      setConfirmApproveOpen(false);
      setEditOpen(false);
      setRejectOpen(false);
      setFeedback("");
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["investigation", settings.apiBaseUrl, id] }),
        queryClient.invalidateQueries({ queryKey: ["investigations"] }),
        queryClient.invalidateQueries({ queryKey: ["audit", settings.apiBaseUrl, id] }),
        queryClient.invalidateQueries({ queryKey: ["audit-global"] }),
      ]);
      if (resp.duplicate_request) {
        notify("info", "Duplicate request ignored", `Already ${resp.status}.`);
      } else if (resp.status === "published") {
        notify("success", "Report published successfully.", `Approved by ${resp.reviewer_id}.`);
      } else if (resp.status === "rejected" || resp.action === "reject") {
        notify("info", "Feedback submitted.", `Investigation status: ${resp.status}.`);
      } else {
        notify("success", "Report approved.", `Status updated to ${resp.status}.`);
      }
    },
    onError: (err) => {
      if (err instanceof ApiError) {
        setActionError({ status: err.status, message: err.message });
        notify("error", "Approval action rejected", err.message);
      } else {
        setActionError({ message: "Unexpected error submitting decision." });
      }
    },
  });

  const archiveMutation = useMutation({
    mutationFn: () =>
      api.archiveInvestigationToRag(id, incidentQuery.data?.service ?? "general"),
    onSuccess: (summary) => {
      notify(
        "success",
        "Saved to Knowledge Base",
        `Indexed ${summary.total_chunks} total chunk(s).`,
      );
      void queryClient.invalidateQueries({ queryKey: ["rag-documents"] });
    },
    onError: (err) => {
      notify("error", "Archive failed", err instanceof ApiError ? err.message : "Failed to save.");
    },
  });

  const rerunMutation = useMutation({
    mutationFn: (incidentId: string) => api.startInvestigation(incidentId),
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

  const deleteMutation = useMutation({
    mutationFn: () => api.deleteInvestigation(id),
    onSuccess: async () => {
      setDeleteOpen(false);
      queryClient.removeQueries({ queryKey: ["investigation", settings.apiBaseUrl, id] });
      queryClient.removeQueries({ queryKey: ["audit", settings.apiBaseUrl, id] });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["investigations"] }),
        queryClient.invalidateQueries({ queryKey: ["incidents"] }),
        queryClient.invalidateQueries({ queryKey: ["audit-global"] }),
      ]);
      notify("success", "Investigation and related activity deleted.");
      navigate("/investigations");
    },
    onError: (err) => {
      notify("error", "Delete failed", err instanceof ApiError ? err.message : "Failed to delete.");
    },
  });

  if (invQuery.isLoading) {
    return (
      <div className="space-y-5">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-16 w-full" />
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
          <div className="lg:col-span-2 space-y-4">
            <Skeleton className="h-56 w-full" />
            <Skeleton className="h-44 w-full" />
          </div>
          <div className="space-y-4">
            <Skeleton className="h-56 w-full" />
            <Skeleton className="h-40 w-full" />
          </div>
        </div>
      </div>
    );
  }

  if (invQuery.isError || !investigation) {
    return (
      <div className="space-y-4">
        <Button variant="ghost" size="sm" onClick={() => navigate("/investigations")}>
          <ArrowLeft className="w-4 h-4" /> Back to Investigations
        </Button>
        <ErrorState
          title="Investigation not found"
          message={invQuery.error?.message ?? "The requested investigation could not be loaded."}
          onRetry={() => void invQuery.refetch()}
        />
      </div>
    );
  }

  const stages = buildStages(investigation.trace_events, investigation.status);
  const serviceName = incidentQuery.data?.service ?? "service";
  const repoName = incidentQuery.data?.repo;

  const submitApprove = () => {
    decisionMutation.mutate({
      idemKey: `ui-approve-${id}-v${investigation.version}`,
      payload: {
        action: "approve",
        reviewer_id: settings.reviewerId,
        feedback: feedback.trim() || undefined,
        expected_version: investigation.version,
      },
    });
  };

  const submitEdit = () => {
    if (!activeReport) return;
    decisionMutation.mutate({
      idemKey: `ui-edit-${id}-v${investigation.version}`,
      payload: {
        action: "edit",
        reviewer_id: settings.reviewerId,
        feedback: feedback.trim() || undefined,
        expected_version: investigation.version,
        edited_report: {
          ...activeReport,
          summary: editSummary.trim(),
          proposed_root_cause: editRootCause.trim() || null,
          suggested_next_step: editNextStep.trim(),
        },
      },
    });
  };

  const submitReject = () => {
    if (!feedback.trim()) {
      setActionError({ message: "Feedback is required when rejecting an investigation." });
      return;
    }
    decisionMutation.mutate({
      idemKey: `ui-reject-${id}-v${investigation.version}`,
      payload: {
        action: "reject",
        reviewer_id: settings.reviewerId,
        feedback: feedback.trim(),
        expected_version: investigation.version,
      },
    });
  };

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4">
        <div className="space-y-2">
          <Link
            to="/investigations"
            className="inline-flex items-center gap-1.5 text-xs font-medium text-[#64748B] hover:text-[#0F172A] no-print"
          >
            <ArrowLeft className="w-3.5 h-3.5" /> All Investigations
          </Link>
          <div className="flex items-center gap-2.5 flex-wrap">
            <h2 className="text-xl sm:text-2xl font-bold tracking-tight text-[#0F172A]">
              {serviceName}
            </h2>
            <StatusBadge status={investigation.status} />
            <OutcomeBadge outcome={investigation.outcome} />
            <ConfidenceBadge confidence={investigation.confidence} />
          </div>
          <p className="text-xs text-[#64748B] font-mono">
            Investigation {shortId(investigation.investigation_id)} · Incident{" "}
            {shortId(investigation.incident_id)}
            {repoName ? ` · ${repoName}` : ""} · v{investigation.version} ·{" "}
            {formatTimestamp(investigation.created_at)}
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap no-print">
          {(investigation.approval_status === "approved" ||
            investigation.approval_status === "edited") && (
            <Button
              variant="outline"
              size="sm"
              disabled={archiveMutation.isPending}
              onClick={() => archiveMutation.mutate()}
            >
              <BookOpen className="w-3.5 h-3.5" />
              {archiveMutation.isPending ? "Saving…" : "Save to Knowledge Base"}
            </Button>
          )}
          <Button
            variant="outline"
            size="sm"
            disabled={rerunMutation.isPending || deleteMutation.isPending}
            onClick={() => rerunMutation.mutate(investigation.incident_id)}
          >
            <RotateCcw className={`w-3.5 h-3.5 ${rerunMutation.isPending ? "iq-loader-spin" : ""}`} />
            {rerunMutation.isPending ? "Re-running…" : "Rerun"}
          </Button>
          <Button variant="outline" size="sm" onClick={() => window.print()}>
            Print Report
          </Button>
          <Button
            variant="danger"
            size="sm"
            disabled={deleteMutation.isPending || rerunMutation.isPending}
            onClick={() => setDeleteOpen(true)}
          >
            <Trash2 className="w-3.5 h-3.5" />
            Delete
          </Button>
        </div>
      </div>

      {/* Live Progress / Lifecycle Tracker */}
      <Card className="p-4 overflow-x-auto">
        <div className="flex items-center justify-between min-w-[600px] gap-2">
          {stages.map((st, idx) => (
            <div key={st.label} className="flex items-center flex-1 last:flex-none gap-2">
              <div className="flex items-center gap-1.5">
                <span
                  className={cn(
                    "w-6 h-6 rounded-full flex items-center justify-center text-[11px] font-bold border shrink-0",
                    st.done
                      ? "bg-emerald-50 border-emerald-300 text-[#059669]"
                      : st.active
                        ? "bg-amber-50 border-amber-300 text-[#D97706]"
                        : "bg-slate-50 border-[#E2E8F0] text-[#94A3B8]",
                  )}
                >
                  {st.done ? <CheckCircle2 className="w-3.5 h-3.5" /> : idx + 1}
                </span>
                <span
                  className={cn(
                    "text-xs font-medium whitespace-nowrap",
                    st.done
                      ? "text-[#0F172A]"
                      : st.active
                        ? "text-[#D97706]"
                        : "text-[#94A3B8]",
                  )}
                >
                  {st.label}
                </span>
              </div>
              {idx < stages.length - 1 && (
                <div
                  className={cn(
                    "h-[2px] flex-1 rounded-full",
                    st.done ? "bg-emerald-300" : "bg-[#E2E8F0]",
                  )}
                />
              )}
            </div>
          ))}
        </div>
        {(investigation.status === "running" || investigation.status === "queued") && (
          <div className="mt-3 pt-3 border-t border-[#E2E8F0] flex items-center gap-3">
            <SignalLoader size={22} />
            <span className="text-xs text-[#64748B]">
              Investigation is running in the background — refreshing automatically.
            </span>
          </div>
        )}
      </Card>

      {/* Run Telemetry */}
      <Card className="px-5 py-3.5 flex flex-wrap gap-x-6 gap-y-2 text-xs text-[#64748B]">
        <span>
          Iterations <strong className="text-[#0F172A] ml-1">{investigation.iteration_count}</strong>
        </span>
        <span>
          Tool Calls <strong className="text-[#0F172A] ml-1">{investigation.tool_call_count}</strong>
        </span>
        <span>
          Duplicates Blocked{" "}
          <strong className="text-[#0F172A] ml-1">{investigation.duplicate_call_count}</strong>
        </span>
        <span>
          Tokens{" "}
          <strong className="text-[#0F172A] ml-1">
            {investigation.token_count.toLocaleString()}
          </strong>
        </span>
        <span>
          Est. Cost{" "}
          <strong className="text-[#0F172A] ml-1">
            ${investigation.estimated_cost_usd.toFixed(4)}
          </strong>
        </span>
        <span>
          Rejections <strong className="text-[#0F172A] ml-1">{investigation.rejection_count}</strong>
        </span>
      </Card>

      {actionError && (
        <div
          className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 flex items-center justify-between gap-3 text-sm text-red-800"
          role="alert"
        >
          <div className="flex items-center gap-2">
            <XCircle className="w-4 h-4 text-[#DC2626] shrink-0" />
            <span>{actionError.message}</span>
          </div>
          {actionError.status === 401 && (
            <Button variant="outline" size="sm" onClick={() => navigate("/settings")}>
              Configure Key
            </Button>
          )}
        </div>
      )}

      {/* Main 2-column Workspace */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5 items-start">
        <div className="lg:col-span-2 space-y-5">
          {/* Report Summary */}
          <Card className="p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold text-[#0F172A] flex items-center gap-2">
                <FileSearch className="w-4 h-4 text-[#2563EB]" />
                {investigation.final_report ? "Approved Final Report" : "Investigation Summary"}
              </h3>
            </div>

            {activeReport ? (
              <div className="space-y-4">
                <p className="text-sm text-[#334155] leading-relaxed">{activeReport.summary}</p>

                {activeReport.proposed_root_cause ? (
                  <div className="rounded-xl border border-emerald-200 bg-emerald-50/60 p-4">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-[#059669]">
                      Proposed Root Cause
                    </p>
                    <p className="text-sm font-semibold text-[#0F172A] mt-1">
                      {activeReport.proposed_root_cause}
                    </p>
                  </div>
                ) : (
                  <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-4 flex items-start gap-2.5">
                    <AlertTriangle className="w-4 h-4 text-[#D97706] shrink-0 mt-0.5" />
                    <div className="text-xs text-amber-900">
                      <p className="font-semibold">Inconclusive Outcome</p>
                      <p className="mt-0.5">
                        No root cause was asserted because available evidence did not uniquely
                        confirm a single hypothesis.
                      </p>
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div className="rounded-xl border border-[#E2E8F0] bg-[#F8FAFC] p-3.5">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-[#64748B] flex items-center gap-1.5">
                      <BookOpen className="w-3.5 h-3.5" /> Documentation
                    </p>
                    <p className="text-xs text-[#334155] mt-1.5 leading-relaxed">
                      {activeReport.documentation_note}
                    </p>
                  </div>
                  <div className="rounded-xl border border-[#E2E8F0] bg-[#F8FAFC] p-3.5">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-[#64748B]">
                      Suggested Next Step
                    </p>
                    <p className="text-xs text-[#334155] mt-1.5 leading-relaxed">
                      {activeReport.suggested_next_step}
                    </p>
                  </div>
                </div>

                {activeReport.limitations.length > 0 && (
                  <div className="pt-1">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-[#64748B] mb-1.5">
                      Limitations &amp; Caveats
                    </p>
                    <ul className="space-y-1 text-xs text-[#475569] list-disc pl-4">
                      {activeReport.limitations.map((lim, i) => (
                        <li key={i}>{lim}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            ) : (
              <p className="text-sm text-[#64748B]">Report draft not available yet.</p>
            )}
          </Card>

          {/* Hypotheses */}
          <Card className="p-5 space-y-3.5">
            <h3 className="text-base font-semibold text-[#0F172A] flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-[#7C3AED]" /> Hypothesis Ledger (
              {investigation.hypotheses.length})
            </h3>
            {investigation.hypotheses.length === 0 ? (
              <p className="text-sm text-[#64748B]">No hypotheses recorded.</p>
            ) : (
              <div className="space-y-3">
                {investigation.hypotheses.map((h) => (
                  <div
                    key={h.id}
                    className={cn(
                      "rounded-xl border p-4 bg-white",
                      h.status === "supported"
                        ? "border-emerald-200 bg-emerald-50/20"
                        : h.status === "refuted"
                          ? "border-red-200 bg-red-50/20"
                          : "border-[#E2E8F0]",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2 mb-2 flex-wrap">
                      <span className="font-mono text-xs font-semibold text-[#0F172A]">
                        {h.id} · Rank #{h.rank}
                      </span>
                      <Badge
                        tone={
                          h.status === "supported"
                            ? "success"
                            : h.status === "refuted"
                              ? "danger"
                              : h.status === "open"
                                ? "blue"
                                : "warning"
                        }
                      >
                        {h.status === "supported" && <CheckCircle2 className="w-3 h-3" />}
                        {h.status === "refuted" && <XCircle className="w-3 h-3" />}
                        {h.status === "inconclusive" && <HelpCircle className="w-3 h-3" />}
                        {h.status}
                      </Badge>
                    </div>
                    <p className="text-sm text-[#0F172A] leading-relaxed">{h.claim}</p>
                    <p className="text-xs text-[#64748B] mt-2">
                      <strong className="text-[#334155]">Falsifier:</strong> {h.falsifier}
                    </p>
                    <div className="flex flex-wrap items-center gap-3 mt-2.5 text-[11px] text-[#64748B]">
                      <span>
                        Tool: <code className="font-mono text-[#0F172A]">{h.suggested_tool}</code>
                      </span>
                      {h.supporting_evidence_ids.length > 0 && (
                        <span className="text-[#059669] font-medium">
                          Supporting: {h.supporting_evidence_ids.join(", ")}
                        </span>
                      )}
                      {h.refuting_evidence_ids.length > 0 && (
                        <span className="text-[#DC2626] font-medium">
                          Contradictory: {h.refuting_evidence_ids.join(", ")}
                        </span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Card>

          {/* Evidence Workspace */}
          <Card className="p-5 space-y-3.5">
            <h3 className="text-base font-semibold text-[#0F172A] flex items-center gap-2">
              <Wrench className="w-4 h-4 text-[#2563EB]" /> Evidence Workspace (
              {investigation.evidence_log.length})
            </h3>
            {investigation.evidence_log.length === 0 ? (
              <p className="text-sm text-[#64748B]">No tool evidence recorded.</p>
            ) : (
              <div className="space-y-3">
                {investigation.evidence_log.map((ev) => {
                  const disp = evidenceDisposition(ev);
                  const open = Boolean(expandedEv[ev.id]);
                  return (
                    <div
                      key={ev.id}
                      className={cn(
                        "rounded-xl border p-4 bg-white border-l-4",
                        disp === "supporting"
                          ? "border-[#E2E8F0] border-l-[#059669]"
                          : disp === "contradictory"
                            ? "border-[#E2E8F0] border-l-[#DC2626]"
                            : "border-[#E2E8F0] border-l-[#94A3B8]",
                      )}
                    >
                      <div className="flex items-start justify-between gap-2 flex-wrap mb-2">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="font-mono text-xs font-bold text-[#0F172A]">{ev.id}</span>
                          <SourceBadge source={ev.source} />
                          <Badge
                            tone={
                              disp === "supporting"
                                ? "success"
                                : disp === "contradictory"
                                  ? "danger"
                                  : "neutral"
                            }
                          >
                            {disp === "supporting" && <CheckCircle2 className="w-3 h-3" />}
                            {disp === "contradictory" && <XCircle className="w-3 h-3" />}
                            {disp === "unverified" && <HelpCircle className="w-3 h-3" />}
                            {disp}
                          </Badge>
                        </div>
                        {ev.excerpt_redacted && (
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => setExpandedEv((p) => ({ ...p, [ev.id]: !open }))}
                          >
                            {open ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
                            {open ? "Hide raw" : "Raw excerpt"}
                          </Button>
                        )}
                      </div>
                      <p className="font-mono text-[11px] text-[#64748B] mb-1.5 break-all">
                        {ev.artifact}
                      </p>
                      <p className="text-sm text-[#334155] leading-relaxed">{ev.summary}</p>
                      {open && ev.excerpt_redacted && (
                        <pre className="mt-3 rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-3 font-mono text-[11px] text-[#0F172A] overflow-x-auto whitespace-pre-wrap break-words">
                          {ev.excerpt_redacted}
                        </pre>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
        </div>

        {/* Right Column: Approval Gate, Activity, Tools, Trace */}
        <div className="space-y-5">
          {/* Human Approval Panel */}
          <Card
            className={cn(
              "p-5 space-y-4 no-print",
              investigation.status === "awaiting_approval" && "border-amber-300 ring-1 ring-amber-200/70",
            )}
          >
            <h3 className="text-base font-semibold text-[#0F172A] flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-[#D97706]" /> Human Approval
            </h3>

            {investigation.status === "awaiting_approval" ? (
              <div className="space-y-3">
                <p className="text-xs text-[#64748B] leading-relaxed">
                  Reviewing as <strong className="text-[#0F172A]">{settings.reviewerId}</strong>.
                  Destination: <code className="font-mono text-[#0F172A]">local_audit_log</code>{" "}
                  (dry-run safe default).
                </p>
                {!settings.approvalApiKey && (
                  <div className="rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-800 flex items-center justify-between gap-2">
                    <span>Approval key not configured.</span>
                    <Button variant="outline" size="sm" onClick={() => navigate("/settings")}>
                      Set Key
                    </Button>
                  </div>
                )}
                <div className="flex flex-col gap-2">
                  <Button
                    variant="success"
                    disabled={decisionMutation.isPending}
                    onClick={() => setConfirmApproveOpen(true)}
                  >
                    <CheckCircle2 className="w-4 h-4" /> Approve &amp; Publish
                  </Button>
                  <Button
                    variant="outline"
                    disabled={decisionMutation.isPending || !activeReport}
                    onClick={() => setEditOpen(true)}
                  >
                    <Edit3 className="w-4 h-4" /> Edit Before Publishing
                  </Button>
                  <Button
                    variant="danger"
                    disabled={decisionMutation.isPending}
                    onClick={() => setRejectOpen(true)}
                  >
                    <XCircle className="w-4 h-4" /> Reject with Feedback
                  </Button>
                </div>
              </div>
            ) : (
              <div className="space-y-3 text-xs text-[#64748B]">
                <p>
                  Decision: <strong className="text-[#0F172A] capitalize">{investigation.approval_status}</strong>
                  {investigation.reviewer_id ? ` by ${investigation.reviewer_id}` : ""}
                </p>
                {investigation.reviewer_feedback && (
                  <p className="rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-2.5 text-[#334155]">
                    {investigation.reviewer_feedback}
                  </p>
                )}
                {investigation.publish_receipt && (
                  <pre className="rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-2.5 font-mono text-[11px] text-[#0F172A] overflow-x-auto">
                    {JSON.stringify(investigation.publish_receipt, null, 2)}
                  </pre>
                )}
              </div>
            )}
          </Card>

          {/* Timeline */}
          {activeReport && activeReport.timeline.length > 0 && (
            <Card className="p-5 space-y-3">
              <h3 className="text-sm font-semibold text-[#0F172A] flex items-center gap-2">
                <Clock className="w-4 h-4 text-[#2563EB]" /> Timeline
              </h3>
              <ol className="space-y-3 border-l-2 border-[#E2E8F0] pl-4">
                {activeReport.timeline.map((entry, idx) => (
                  <li key={idx} className="relative text-xs text-[#475569] leading-relaxed">
                    <span className="absolute -left-[21px] top-1.5 w-2.5 h-2.5 rounded-full bg-[#2563EB] ring-2 ring-white" />
                    {entry}
                  </li>
                ))}
              </ol>
            </Card>
          )}

          {/* Tool Executions */}
          <Card className="p-5 space-y-3">
            <h3 className="text-sm font-semibold text-[#0F172A] flex items-center gap-2">
              <Terminal className="w-4 h-4 text-[#64748B]" /> Tool Calls (
              {investigation.tool_history.length})
            </h3>
            {investigation.tool_history.length === 0 ? (
              <p className="text-xs text-[#64748B]">No tool calls recorded.</p>
            ) : (
              <div className="space-y-2">
                {investigation.tool_history.map((tc, i) => (
                  <div key={i} className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <code className="font-mono text-[11px] font-medium text-[#0F172A]">
                        {tc.tool_name}
                      </code>
                      <Badge
                        tone={tc.status === "ok" ? "success" : tc.status === "error" ? "danger" : "warning"}
                      >
                        {tc.status}
                      </Badge>
                    </div>
                    <p className="text-[11px] text-[#64748B] mt-1 font-mono break-all">
                      {tc.duration_ms}ms · {tc.artifact || tc.summary}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </Card>

          {/* Audit Activity */}
          <Card className="p-5 space-y-3">
            <h3 className="text-sm font-semibold text-[#0F172A] flex items-center gap-2">
              <History className="w-4 h-4 text-[#7C3AED]" /> Audit Activity
            </h3>
            {(auditQuery.data ?? []).length === 0 ? (
              <p className="text-xs text-[#64748B]">No audit entries yet.</p>
            ) : (
              <ol className="space-y-2.5 border-l-2 border-[#E2E8F0] pl-4">
                {(auditQuery.data ?? []).map((ev) => (
                  <li key={ev.id} className="relative text-xs">
                    <span className="absolute -left-[21px] top-1.5 w-2.5 h-2.5 rounded-full bg-[#7C3AED] ring-2 ring-white" />
                    <p className="font-mono font-medium text-[#0F172A]">{ev.event_type}</p>
                    <p className="text-[#64748B]">
                      {ev.actor} · {formatTimestamp(ev.created_at)}
                    </p>
                  </li>
                ))}
              </ol>
            )}
          </Card>

          {/* Expandable Execution Trace */}
          <Card className="p-3 no-print">
            <button
              type="button"
              onClick={() => setShowTrace((p) => !p)}
              className="w-full flex items-center justify-between text-xs font-medium text-[#475569] px-2 py-1 cursor-pointer"
            >
              <span>Execution Trace ({investigation.trace_events.length})</span>
              {showTrace ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
            </button>
            {showTrace && (
              <pre className="mt-2 rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-3 font-mono text-[11px] text-[#334155] overflow-x-auto whitespace-pre-wrap">
                {investigation.trace_events.join("\n")}
              </pre>
            )}
          </Card>
        </div>
      </div>

      {/* Approve Confirmation Modal */}
      <Modal
        open={confirmApproveOpen}
        onClose={() => setConfirmApproveOpen(false)}
        title="Confirm Approval & Publication"
        description="This publishes the exact report shown below to local_audit_log (dry-run)."
      >
        <div className="space-y-4">
          <div className="rounded-xl border border-[#E2E8F0] bg-[#F8FAFC] p-3.5 text-xs text-[#334155] leading-relaxed">
            {activeReport?.summary}
          </div>
          <div className="space-y-1.5">
            <label htmlFor="approve-note" className="text-xs font-medium text-[#334155]">
              Optional reviewer note
            </label>
            <Textarea
              id="approve-note"
              rows={2}
              value={feedback}
              onChange={(e) => setFeedback(e.target.value)}
              placeholder="Optional note for the audit log…"
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setConfirmApproveOpen(false)}>
              Cancel
            </Button>
            <Button variant="success" disabled={decisionMutation.isPending} onClick={submitApprove}>
              {decisionMutation.isPending ? "Publishing…" : "Confirm Approve"}
            </Button>
          </div>
        </div>
      </Modal>

      {/* Edit Report Modal */}
      <Modal
        open={editOpen}
        onClose={() => setEditOpen(false)}
        title="Edit Report Before Publishing"
        description="Edits are re-validated and secret-redacted on the backend before publication."
        maxWidth="max-w-xl"
      >
        <div className="space-y-3.5">
          <div className="space-y-1.5">
            <label htmlFor="ed-sum" className="text-xs font-medium text-[#334155]">
              Summary
            </label>
            <Textarea id="ed-sum" rows={4} value={editSummary} onChange={(e) => setEditSummary(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="ed-root" className="text-xs font-medium text-[#334155]">
              Proposed Root Cause (optional)
            </label>
            <Input id="ed-root" value={editRootCause} onChange={(e) => setEditRootCause(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="ed-next" className="text-xs font-medium text-[#334155]">
              Suggested Next Step
            </label>
            <Textarea id="ed-next" rows={3} value={editNextStep} onChange={(e) => setEditNextStep(e.target.value)} />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={() => setEditOpen(false)}>
              Cancel
            </Button>
            <Button variant="primary" disabled={decisionMutation.isPending} onClick={submitEdit}>
              {decisionMutation.isPending ? "Saving…" : "Save Edit & Publish"}
            </Button>
          </div>
        </div>
      </Modal>

      {/* Reject Modal */}
      <Modal
        open={rejectOpen}
        onClose={() => setRejectOpen(false)}
        title="Reject Investigation with Feedback"
        description="The agent will re-investigate using your feedback (up to the configured rejection cap)."
      >
        <div className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="rej-fb" className="text-xs font-medium text-[#334155]">
              Reviewer Feedback *
            </label>
            <Textarea
              id="rej-fb"
              rows={3}
              value={feedback}
              onChange={(e) => setFeedback(e.target.value)}
              placeholder="Explain what evidence was missed or which file/config to inspect…"
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setRejectOpen(false)}>
              Cancel
            </Button>
            <Button variant="danger" disabled={decisionMutation.isPending} onClick={submitReject}>
              {decisionMutation.isPending ? "Submitting…" : "Reject Investigation"}
            </Button>
          </div>
        </div>
      </Modal>

      {/* Delete Confirmation Modal */}
      <Modal
        open={deleteOpen}
        onClose={() => setDeleteOpen(false)}
        title="Delete Investigation?"
        description="This removes this investigation run, its approvals, and its related activity log entries. The underlying incident remains preserved."
      >
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="outline" onClick={() => setDeleteOpen(false)}>
            Cancel
          </Button>
          <Button
            variant="danger"
            disabled={deleteMutation.isPending}
            onClick={() => deleteMutation.mutate()}
          >
            <Trash2 className="w-3.5 h-3.5" />
            {deleteMutation.isPending ? "Deleting…" : "Confirm Delete"}
          </Button>
        </div>
      </Modal>
    </div>
  );
}
