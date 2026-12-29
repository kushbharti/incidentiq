import type {
  ApprovalDecisionPayload,
  ApprovalDecisionResponse,
  AuditLogEntry,
  AutomationRuleCreatePayload,
  AutomationRuleRecord,
  AutomationRuleUpdatePayload,
  DemoRepoStatusResponse,
  GitHubRepoValidateResponse,
  HealthResponse,
  IncidentCreatePayload,
  IncidentRecord,
  IncidentSubmitResponse,
  IncomingEventRecord,
  IngestionSummary,
  IntegrationStatusItem,
  InvestigationResult,
  KnowledgeDocumentSummary,
  ParsedIncident,
  RetrievedChunk,
} from "../../types/api";
import { apiRequest, type RequestConfig } from "./client";

export function createEndpoints(config: RequestConfig) {
  return {
    getHealth: (signal?: AbortSignal) =>
      apiRequest<HealthResponse>(config, "/health", { signal }),

    listIncidents: (limit = 100, signal?: AbortSignal) =>
      apiRequest<{ items: IncidentRecord[]; count: number }>(
        config,
        `/api/v1/incidents?limit=${limit}`,
        { signal },
      ),

    getIncident: (incidentId: string, signal?: AbortSignal) =>
      apiRequest<IncidentRecord>(
        config,
        `/api/v1/incidents/${encodeURIComponent(incidentId)}`,
        { signal },
      ),

    parsePreview: (payload: {
      service: string;
      raw_log: string;
      error_message?: string;
      repo?: string;
      commit_sha?: string;
      run_id?: string;
    }) =>
      apiRequest<ParsedIncident>(config, "/api/v1/incidents/parse", {
        method: "POST",
        body: JSON.stringify(payload),
      }),

    submitIncident: (payload: IncidentCreatePayload, autoInvestigate = false) =>
      apiRequest<IncidentSubmitResponse>(
        config,
        `/api/v1/incidents?auto_investigate=${autoInvestigate ? "true" : "false"}`,
        {
          method: "POST",
          body: JSON.stringify(payload),
        },
      ),

    startInvestigation: (incidentId: string) =>
      apiRequest<InvestigationResult>(
        config,
        `/api/v1/investigations/${encodeURIComponent(incidentId)}`,
        { method: "POST" },
      ),

    listInvestigations: (status?: string, limit = 100, signal?: AbortSignal) => {
      const qs = status
        ? `?status=${encodeURIComponent(status)}&limit=${limit}`
        : `?limit=${limit}`;
      return apiRequest<InvestigationResult[]>(config, `/api/v1/investigations${qs}`, { signal });
    },

    getInvestigation: (investigationId: string, signal?: AbortSignal) =>
      apiRequest<InvestigationResult>(
        config,
        `/api/v1/investigations/${encodeURIComponent(investigationId)}`,
        { signal },
      ),

    deleteInvestigation: (investigationId: string) =>
      apiRequest<void>(
        config,
        `/api/v1/investigations/${encodeURIComponent(investigationId)}`,
        { method: "DELETE" },
        true,
      ),

    submitDecision: (
      investigationId: string,
      payload: ApprovalDecisionPayload,
      idempotencyKey?: string,
    ) =>
      apiRequest<ApprovalDecisionResponse>(
        config,
        `/api/v1/investigations/${encodeURIComponent(investigationId)}/decision`,
        {
          method: "POST",
          headers: idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined,
          body: JSON.stringify(payload),
        },
        true,
      ),

    getInvestigationAudit: (investigationId: string, signal?: AbortSignal) =>
      apiRequest<AuditLogEntry[]>(
        config,
        `/api/v1/investigations/${encodeURIComponent(investigationId)}/audit`,
        { signal },
      ),

    listRecentAudit: (limit = 100, signal?: AbortSignal) =>
      apiRequest<AuditLogEntry[]>(config, `/api/v1/audit?limit=${limit}`, { signal }),

    listRagDocuments: (signal?: AbortSignal) =>
      apiRequest<KnowledgeDocumentSummary[]>(config, "/api/v1/rag/documents", { signal }),

    ingestRagDocs: () =>
      apiRequest<IngestionSummary>(config, "/api/v1/rag/ingest", { method: "POST" }),

    searchRagDocs: (query: string, topK = 4, service?: string) => {
      const params = new URLSearchParams({ q: query, top_k: String(topK) });
      if (service?.trim()) params.set("service", service.trim());
      return apiRequest<RetrievedChunk[]>(config, `/api/v1/rag/search?${params.toString()}`);
    },

    uploadRagDocument: (payload: {
      file: File;
      title?: string;
      service: string;
      docType: string;
    }) => {
      const form = new FormData();
      form.append("file", payload.file);
      if (payload.title?.trim()) form.append("title", payload.title.trim());
      form.append("service", payload.service.trim() || "general");
      form.append("doc_type", payload.docType.trim() || "runbook");
      return apiRequest<IngestionSummary>(config, "/api/v1/rag/upload", {
        method: "POST",
        body: form,
      });
    },

    archiveInvestigationToRag: (investigationId: string, service: string) =>
      apiRequest<IngestionSummary>(
        config,
        `/api/v1/rag/from-investigation/${encodeURIComponent(investigationId)}?service=${encodeURIComponent(service || "general")}`,
        { method: "POST" },
        true,
      ),

    listIncomingEvents: (params?: { status?: string; source?: string; limit?: number }, signal?: AbortSignal) => {
      const qs = new URLSearchParams();
      if (params?.status) qs.set("status", params.status);
      if (params?.source) qs.set("source", params.source);
      qs.set("limit", String(params?.limit ?? 100));
      return apiRequest<IncomingEventRecord[]>(config, `/api/v1/events?${qs.toString()}`, {
        signal,
      });
    },

    listAutomationRules: (signal?: AbortSignal) =>
      apiRequest<AutomationRuleRecord[]>(config, "/api/v1/automation-rules", { signal }),

    createAutomationRule: (payload: AutomationRuleCreatePayload) =>
      apiRequest<AutomationRuleRecord>(
        config,
        "/api/v1/automation-rules",
        {
          method: "POST",
          body: JSON.stringify(payload),
        },
        true,
      ),

    updateAutomationRule: (ruleId: string, payload: AutomationRuleUpdatePayload) =>
      apiRequest<AutomationRuleRecord>(
        config,
        `/api/v1/automation-rules/${encodeURIComponent(ruleId)}`,
        {
          method: "PATCH",
          body: JSON.stringify(payload),
        },
        true,
      ),

    deleteAutomationRule: (ruleId: string) =>
      apiRequest<void>(
        config,
        `/api/v1/automation-rules/${encodeURIComponent(ruleId)}`,
        { method: "DELETE" },
        true,
      ),

    getIntegrationsStatus: (signal?: AbortSignal) =>
      apiRequest<IntegrationStatusItem[]>(config, "/api/v1/integrations/status", { signal }),

    validateGitHubRepo: (repo: string) =>
      apiRequest<GitHubRepoValidateResponse>(config, "/api/v1/integrations/github/validate", {
        method: "POST",
        body: JSON.stringify({ repo }),
      }),

    getDemoRepoStatus: (repo: string, signal?: AbortSignal) =>
      apiRequest<DemoRepoStatusResponse>(
        config,
        `/api/v1/integrations/demo-status?repo=${encodeURIComponent(repo.trim())}`,
        { signal },
      ),
  };
}
