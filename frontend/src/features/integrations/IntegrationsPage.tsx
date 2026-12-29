import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, Copy, ExternalLink, FlaskConical, Plug, RefreshCw, XCircle } from "lucide-react";
import { Badge, Button, Card, Input, Skeleton } from "../../components/ui/primitives";
import { ErrorState } from "../../components/feedback/States";
import { useToast } from "../../components/feedback/Toast";
import { useAuth } from "../../lib/auth";
import { copyToClipboard, shortId } from "../../lib/utils";
import type { DemoRepoStatusResponse, GitHubRepoValidateResponse, IntegrationStatusItem } from "../../types/api";

const STATUS_TONE: Record<
  IntegrationStatusItem["status"],
  "success" | "blue" | "warning" | "danger" | "neutral"
> = {
  connected: "success",
  configured: "blue",
  degraded: "warning",
  disconnected: "danger",
  disabled: "neutral",
};

export function IntegrationsPage() {
  const { api, settings } = useAuth();
  const { notify } = useToast();

  const [repo, setRepo] = useState("kushbharti/KrishiMitra-");
  const [validation, setValidation] = useState<GitHubRepoValidateResponse | null>(null);
  const [demoRepo, setDemoRepo] = useState("your-user/incidentiq-demo-shop");
  const [demoStatus, setDemoStatus] = useState<DemoRepoStatusResponse | null>(null);
  const [demoLoading, setDemoLoading] = useState(false);

  const checkDemoStatus = async () => {
    if (!demoRepo.trim()) return;
    setDemoLoading(true);
    try {
      const data = await api.getDemoRepoStatus(demoRepo.trim());
      setDemoStatus(data);
    } catch (err) {
      notify("error", "Demo status check failed", (err as Error).message);
    } finally {
      setDemoLoading(false);
    }
  };

  const statusQuery = useQuery({
    queryKey: ["integrations-status", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.getIntegrationsStatus(signal),
  });

  const validateMutation = useMutation({
    mutationFn: () => api.validateGitHubRepo(repo.trim()),
    onSuccess: (res) => {
      setValidation(res);
      notify(
        res.accessible ? "success" : "error",
        res.accessible ? "Repository accessible" : "Repository validation failed",
        res.accessible ? `${res.repo} (${res.latest_sha?.slice(0, 8) ?? "empty"})` : res.error ?? "",
      );
    },
    onError: (err) => {
      notify("error", "Validation error", (err as Error).message);
    },
  });

  const webhookUrl = `${settings.apiBaseUrl.replace(/\/+$/, "")}/api/v1/webhooks/github`;

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-[#0F172A]">Integrations</h2>
          <p className="text-sm text-[#64748B]">
            Live connection health across GitHub, FastMCP observability, webhooks, OpenRouter, and
            PostgreSQL. Secrets remain strictly on the backend.
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={statusQuery.isFetching}
          onClick={() => void statusQuery.refetch()}
        >
          <RefreshCw className={`w-3.5 h-3.5 ${statusQuery.isFetching ? "iq-loader-spin" : ""}`} />
          Refresh Status
        </Button>
      </div>

      {statusQuery.isError && (
        <ErrorState message={statusQuery.error.message} onRetry={() => void statusQuery.refetch()} />
      )}

      {statusQuery.isLoading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {[1, 2, 3, 4].map((i) => (
            <Skeleton key={i} className="h-36 w-full" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {(statusQuery.data ?? []).map((item) => (
            <Card key={item.key} className="p-5 space-y-3">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h3 className="text-sm font-semibold text-[#0F172A]">{item.name}</h3>
                  <p className="text-xs text-[#64748B] mt-1">{item.summary}</p>
                </div>
                <Badge tone={STATUS_TONE[item.status]}>{item.status}</Badge>
              </div>
              {Object.keys(item.details).length > 0 && (
                <dl className="grid grid-cols-2 gap-2 pt-2 border-t border-[#E2E8F0] text-[11px]">
                  {Object.entries(item.details).map(([k, v]) => (
                    <div key={k} className="min-w-0">
                      <dt className="text-[#64748B] capitalize">{k.replace(/_/g, " ")}</dt>
                      <dd className="font-mono text-[#0F172A] truncate" title={v}>
                        {v}
                      </dd>
                    </div>
                  ))}
                </dl>
              )}
            </Card>
          ))}
        </div>
      )}

      {/* Validate GitHub Repo Access */}
      <Card className="p-5 space-y-3">
        <div className="flex items-center gap-2">
          <Plug className="w-4 h-4 text-[#2563EB]" />
          <h3 className="text-sm font-semibold text-[#0F172A]">Validate GitHub Repository Access</h3>
        </div>
        <form
          className="flex flex-col sm:flex-row gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!repo.trim()) return;
            validateMutation.mutate();
          }}
        >
          <Input
            value={repo}
            onChange={(e) => setRepo(e.target.value)}
            placeholder="owner/repo"
            className="font-mono text-xs"
          />
          <Button type="submit" variant="primary" disabled={validateMutation.isPending}>
            {validateMutation.isPending ? "Checking…" : "Validate Access"}
          </Button>
        </form>
        {validation && (
          <div
            className={`rounded-lg border p-3 text-xs flex items-center gap-2 ${
              validation.accessible
                ? "bg-emerald-50 border-emerald-200 text-emerald-900"
                : "bg-red-50 border-red-200 text-red-900"
            }`}
          >
            {validation.accessible ? (
              <CheckCircle2 className="w-4 h-4 shrink-0 text-[#059669]" />
            ) : (
              <XCircle className="w-4 h-4 shrink-0 text-[#DC2626]" />
            )}
            <span>
              {validation.accessible
                ? `Read access confirmed for ${validation.repo}. Latest commit: ${validation.latest_sha ?? "none"}`
                : `Access failed for ${validation.repo}: ${validation.error ?? "unknown error"}`}
            </span>
          </div>
        )}
      </Card>

      {/* Demo Repository Live Monitor */}
      <Card className="p-5 space-y-4">
        <div className="flex items-center justify-between gap-2 flex-wrap">
          <div className="flex items-center gap-2">
            <FlaskConical className="w-4 h-4 text-[#7C3AED]" />
            <h3 className="text-sm font-semibold text-[#0F172A]">Demo Repository Monitor</h3>
            <Badge tone="violet">demo</Badge>
          </div>
          <span className="text-[11px] text-[#64748B]">
            Reads live GitHub CI &amp; webhook records — zero fake data
          </span>
        </div>
        <form
          className="flex flex-col sm:flex-row gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void checkDemoStatus();
          }}
        >
          <Input
            value={demoRepo}
            onChange={(e) => setDemoRepo(e.target.value)}
            placeholder="owner/incidentiq-demo-shop"
            className="font-mono text-xs"
          />
          <Button type="submit" variant="outline" disabled={demoLoading}>
            <RefreshCw className={`w-3.5 h-3.5 ${demoLoading ? "iq-loader-spin" : ""}`} />
            {demoLoading ? "Checking…" : "Load Demo Status"}
          </Button>
        </form>
        {demoStatus && (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
            <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 space-y-1">
              <p className="text-[#64748B]">Repository Connection</p>
              <Badge tone={demoStatus.repo_accessible ? "success" : "danger"}>
                {demoStatus.repo_accessible ? "accessible" : "unavailable"}
              </Badge>
              {demoStatus.repo_error && (
                <p className="text-[11px] text-[#DC2626] mt-1">{demoStatus.repo_error}</p>
              )}
            </div>
            <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 space-y-1">
              <p className="text-[#64748B]">Latest CI Run</p>
              <Badge
                tone={
                  demoStatus.latest_ci_conclusion === "success"
                    ? "success"
                    : demoStatus.latest_ci_conclusion === "failure"
                      ? "danger"
                      : "neutral"
                }
              >
                {demoStatus.latest_ci_conclusion ?? "none received"}
              </Badge>
              {demoStatus.latest_ci_run_url && (
                <a
                  href={demoStatus.latest_ci_run_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-[11px] text-[#2563EB] hover:underline mt-1"
                >
                  Run #{demoStatus.latest_ci_run_id} <ExternalLink className="w-3 h-3" />
                </a>
              )}
            </div>
            <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 space-y-1">
              <p className="text-[#64748B]">Latest Webhook Event</p>
              <p className="font-mono font-semibold text-[#0F172A]">
                {demoStatus.latest_event?.processing_status ?? "none"}
              </p>
              <p className="text-[11px] text-[#64748B]">{demoStatus.event_count} event(s) total</p>
            </div>
            <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 space-y-1">
              <p className="text-[#64748B]">Latest Investigation</p>
              {demoStatus.latest_investigation_id ? (
                <>
                  <Badge tone={demoStatus.latest_investigation_outcome === "completed" ? "success" : "warning"}>
                    {demoStatus.latest_investigation_outcome} · {demoStatus.latest_investigation_status}
                  </Badge>
                  <Link
                    to={`/investigations/${demoStatus.latest_investigation_id}`}
                    className="block font-mono text-[11px] text-[#2563EB] hover:underline mt-1"
                  >
                    Open {shortId(demoStatus.latest_investigation_id)} ({demoStatus.failed_investigation_count} retained)
                  </Link>
                </>
              ) : (
                <p className="text-[#64748B]">None created yet</p>
              )}
            </div>
          </div>
        )}
      </Card>

      {/* Native GitHub Webhook Endpoint Info */}
      <Card className="p-5 space-y-2.5">
        <div className="flex items-center justify-between gap-2 flex-wrap">
          <h3 className="text-sm font-semibold text-[#0F172A]">
            GitHub Actions Webhook Endpoint (`workflow_run`)
          </h3>
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              void copyToClipboard(webhookUrl).then((ok) =>
                notify(ok ? "success" : "error", ok ? "Webhook URL copied." : "Copy failed."),
              );
            }}
          >
            <Copy className="w-3.5 h-3.5" /> Copy URL
          </Button>
        </div>
        <code className="block rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 font-mono text-xs text-[#0F172A] break-all">
          POST {webhookUrl}
        </code>
        <p className="text-xs text-[#64748B]">
          Supports GitHub&apos;s native <code className="font-mono">X-Hub-Signature-256</code>{" "}
          header (HMAC-SHA256 using <code className="font-mono">WEBHOOK_SECRET</code>) and the{" "}
          <code className="font-mono">X-GitHub-Event: workflow_run</code> event. Failed runs are
          normalized, deduplicated, checked against your Automation Rules, and automatically
          investigated.
        </p>
      </Card>
    </div>
  );
}
