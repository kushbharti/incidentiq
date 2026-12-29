import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { Play, SearchCode } from "lucide-react";
import { Button, Card, Input, Select, Textarea } from "../../components/ui/primitives";
import { SignalLoader } from "../../components/feedback/SignalLoader";
import { ErrorState } from "../../components/feedback/States";
import { useToast } from "../../components/feedback/Toast";
import { useAuth } from "../../lib/auth";
import { ApiError } from "../../lib/api/client";
import type { ParsedIncident } from "../../types/api";

const schema = z.object({
  source: z.enum(["monitoring", "github_actions", "github_issue", "manual"]),
  service: z.string().trim().min(1, "Service name is required.").max(120),
  error_message: z.string().trim().min(1, "Error message is required.").max(4000),
  repo: z
    .string()
    .trim()
    .refine(
      (v) => v === "" || (/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(v) && !v.includes("..")),
      "Use valid 'owner/repo' format without '..'.",
    ),
  commit_sha: z
    .string()
    .trim()
    .refine(
      (v) => v === "" || /^[0-9a-fA-F]{7,40}$/.test(v),
      "Commit SHA must be 7–40 hexadecimal characters.",
    ),
  run_id: z
    .string()
    .trim()
    .refine((v) => v === "" || /^\d+$/.test(v), "Workflow run ID must contain digits only."),
  raw_log: z.string().max(100_000),
});

type FormValues = z.infer<typeof schema>;

export function NewInvestigationPage() {
  const { api } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { notify } = useToast();

  const [preview, setPreview] = useState<ParsedIncident | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [stageMessage, setStageMessage] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    getValues,
    formState: { errors, isSubmitting },
  } = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: {
      source: "monitoring",
      service: "",
      error_message: "",
      repo: "",
      commit_sha: "",
      run_id: "",
      raw_log: "",
    },
  });

  const handlePreview = async () => {
    setSubmitError(null);
    const vals = getValues();
    if (!vals.raw_log.trim()) {
      setSubmitError("Paste a raw error log before previewing parsing.");
      return;
    }
    setPreviewLoading(true);
    try {
      const parsed = await api.parsePreview({
        service: vals.service.trim() || "unknown",
        error_message: vals.error_message.trim() || undefined,
        raw_log: vals.raw_log,
        repo: vals.repo.trim() || undefined,
        commit_sha: vals.commit_sha.trim() || undefined,
        run_id: vals.run_id.trim() || undefined,
      });
      setPreview(parsed);
    } catch (err) {
      setSubmitError(err instanceof ApiError ? err.message : "Log parse preview failed.");
    } finally {
      setPreviewLoading(false);
    }
  };

  const onSubmit = async (values: FormValues) => {
    setSubmitError(null);
    setStageMessage("Validating and submitting incident…");
    try {
      const incident = await api.submitIncident(
        {
          source: values.source,
          service: values.service,
          error_message: values.error_message,
          raw_log: values.raw_log.trim() || undefined,
          repo: values.repo || undefined,
          commit_sha: values.commit_sha || undefined,
          run_id: values.run_id || undefined,
        },
        false,
      );

      setStageMessage("Running evidence-driven investigation…");
      const investigation = await api.startInvestigation(incident.incident_id);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["investigations"] }),
        queryClient.invalidateQueries({ queryKey: ["incidents"] }),
        queryClient.invalidateQueries({ queryKey: ["audit-global"] }),
      ]);
      notify("success", "Investigation created successfully.", `ID: ${investigation.investigation_id.slice(0, 8)}…`);
      navigate(`/investigations/${investigation.investigation_id}`);
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Failed to start investigation.";
      setSubmitError(msg);
      notify("error", "Investigation failed", msg);
    } finally {
      setStageMessage(null);
    }
  };

  return (
    <div className="max-w-3xl space-y-5">
      <div>
        <h2 className="text-xl font-bold tracking-tight text-[#0F172A]">Start New Investigation</h2>
        <p className="text-sm text-[#64748B] mt-0.5">
          Submit real CI logs, monitoring alerts, or GitHub details. Every investigation pauses for
          human approval before publishing.
        </p>
      </div>

      {submitError && <ErrorState title="Submission error" message={submitError} />}

      {isSubmitting && stageMessage && (
        <Card className="p-8 flex flex-col items-center justify-center">
          <SignalLoader
            size={44}
            label={stageMessage}
            sublabel="Analyzing incident details, checking evidence, and drafting a report."
          />
        </Card>
      )}

      <Card className="p-5 sm:p-6">
        <form onSubmit={handleSubmit(onSubmit)} className="grid grid-cols-1 sm:grid-cols-2 gap-4" noValidate>
          <div className="space-y-1.5">
            <label htmlFor="source" className="text-xs font-semibold text-[#334155]">
              Incident Source
            </label>
            <Select id="source" {...register("source")}>
              <option value="monitoring">Monitoring / Runtime Error</option>
              <option value="github_actions">GitHub Actions Workflow</option>
              <option value="github_issue">GitHub Issue</option>
              <option value="manual">Manual Stack Trace</option>
            </Select>
          </div>

          <div className="space-y-1.5">
            <label htmlFor="service" className="text-xs font-semibold text-[#334155]">
              Service Name *
            </label>
            <Input
              id="service"
              placeholder="e.g., krishimitra-api or checkout"
              {...register("service")}
            />
            {errors.service && <p className="text-xs text-[#DC2626]">{errors.service.message}</p>}
          </div>

          <div className="sm:col-span-2 space-y-1.5">
            <label htmlFor="error_message" className="text-xs font-semibold text-[#334155]">
              Error Summary *
            </label>
            <Input
              id="error_message"
              placeholder="e.g., ConfigurationError: DNS query name does not exist"
              {...register("error_message")}
            />
            {errors.error_message && (
              <p className="text-xs text-[#DC2626]">{errors.error_message.message}</p>
            )}
          </div>

          <div className="space-y-1.5">
            <label htmlFor="repo" className="text-xs font-semibold text-[#334155]">
              GitHub Repository (optional)
            </label>
            <Input id="repo" placeholder="owner/repo" className="font-mono text-xs" {...register("repo")} />
            {errors.repo && <p className="text-xs text-[#DC2626]">{errors.repo.message}</p>}
          </div>

          <div className="space-y-1.5">
            <label htmlFor="commit_sha" className="text-xs font-semibold text-[#334155]">
              Commit SHA (optional)
            </label>
            <Input
              id="commit_sha"
              placeholder="7–40 hex characters"
              className="font-mono text-xs"
              {...register("commit_sha")}
            />
            {errors.commit_sha && (
              <p className="text-xs text-[#DC2626]">{errors.commit_sha.message}</p>
            )}
          </div>

          <div className="sm:col-span-2 space-y-1.5">
            <label htmlFor="run_id" className="text-xs font-semibold text-[#334155]">
              Failed Workflow Run ID (optional)
            </label>
            <Input
              id="run_id"
              placeholder="e.g., 51973151669"
              className="font-mono text-xs sm:max-w-xs"
              {...register("run_id")}
            />
            {errors.run_id && <p className="text-xs text-[#DC2626]">{errors.run_id.message}</p>}
          </div>

          <div className="sm:col-span-2 space-y-1.5">
            <label htmlFor="raw_log" className="text-xs font-semibold text-[#334155]">
              Raw Error Log / Stack Trace
            </label>
            <Textarea
              id="raw_log"
              rows={7}
              className="font-mono text-xs leading-relaxed"
              placeholder="Paste raw Python tracebacks, Render logs, or GitHub Actions failure output…"
              {...register("raw_log")}
            />
            {errors.raw_log && <p className="text-xs text-[#DC2626]">{errors.raw_log.message}</p>}
          </div>

          <div className="sm:col-span-2 flex flex-wrap items-center gap-3 pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => void handlePreview()}
              disabled={previewLoading || isSubmitting}
            >
              <SearchCode className="w-4 h-4" />
              {previewLoading ? "Parsing…" : "Preview Parse"}
            </Button>
            <Button type="submit" variant="primary" size="lg" disabled={isSubmitting}>
              <Play className="w-4 h-4" />
              {isSubmitting ? "Investigating…" : "Start Investigation"}
            </Button>
          </div>
        </form>
      </Card>

      {preview && (
        <Card className="p-5 space-y-3">
          <h3 className="text-sm font-semibold text-[#0F172A]">Deterministic Parse Preview</h3>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
            <div className="rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-3">
              <p className="text-[#64748B]">Parse Status</p>
              <p className="font-semibold text-[#0F172A] mt-0.5 capitalize">{preview.parse_status}</p>
            </div>
            <div className="rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-3">
              <p className="text-[#64748B]">Category</p>
              <p className="font-semibold text-[#0F172A] mt-0.5">{preview.error_category}</p>
            </div>
            <div className="rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-3">
              <p className="text-[#64748B]">Error Type</p>
              <p className="font-mono font-semibold text-[#0F172A] mt-0.5 truncate">
                {preview.error_type ?? "none"}
              </p>
            </div>
            <div className="rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-3">
              <p className="text-[#64748B]">Primary Location</p>
              <p className="font-mono font-semibold text-[#0F172A] mt-0.5 truncate">
                {preview.primary_file
                  ? `${preview.primary_file}:${preview.primary_line ?? "?"}`
                  : "none"}
              </p>
            </div>
          </div>
          {preview.warnings.length > 0 && (
            <p className="text-xs text-[#D97706]">Warnings: {preview.warnings.join(" · ")}</p>
          )}
        </Card>
      )}
    </div>
  );
}
