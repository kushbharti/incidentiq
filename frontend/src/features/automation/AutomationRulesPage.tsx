import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Power, Trash2, Zap } from "lucide-react";
import { Badge, Button, Card, Input, Modal, Select, Skeleton } from "../../components/ui/primitives";
import { EmptyState, ErrorState } from "../../components/feedback/States";
import { useToast } from "../../components/feedback/Toast";
import { ApiError } from "../../lib/api/client";
import { useAuth } from "../../lib/auth";
import { formatTimestamp, shortId } from "../../lib/utils";
import type { AutomationEventSource } from "../../types/api";

export function AutomationRulesPage() {
  const { api, settings } = useAuth();
  const queryClient = useQueryClient();
  const { notify } = useToast();

  const [createOpen, setCreateOpen] = useState(false);
  const [deleteId, setDeleteId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [eventSource, setEventSource] = useState<AutomationEventSource>("github_actions");
  const [repoOrService, setRepoOrService] = useState("");

  const rulesQuery = useQuery({
    queryKey: ["automation-rules", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.listAutomationRules(signal),
  });

  const createMutation = useMutation({
    mutationFn: () =>
      api.createAutomationRule({
        name: name.trim(),
        enabled: true,
        event_source: eventSource,
        repo_or_service: repoOrService.trim() || undefined,
        action: "auto_investigate",
      }),
    onSuccess: async () => {
      setCreateOpen(false);
      setName("");
      setRepoOrService("");
      await queryClient.invalidateQueries({ queryKey: ["automation-rules"] });
      notify("success", "Automation rule created.");
    },
    onError: (err) => {
      notify("error", "Could not create rule", err instanceof ApiError ? err.message : "Failed.");
    },
  });

  const toggleMutation = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      api.updateAutomationRule(id, { enabled }),
    onSuccess: async (updated) => {
      await queryClient.invalidateQueries({ queryKey: ["automation-rules"] });
      notify("info", `Rule ${updated.enabled ? "enabled" : "disabled"}.`, updated.name);
    },
    onError: (err) => {
      notify("error", "Could not update rule", err instanceof ApiError ? err.message : "Failed.");
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.deleteAutomationRule(id),
    onSuccess: async () => {
      setDeleteId(null);
      await queryClient.invalidateQueries({ queryKey: ["automation-rules"] });
      notify("success", "Automation rule deleted.");
    },
    onError: (err) => {
      notify("error", "Could not delete rule", err instanceof ApiError ? err.message : "Failed.");
    },
  });

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-[#0F172A]">Automation Rules</h2>
          <p className="text-sm text-[#64748B]">
            Automatically launch LangGraph investigations when matching GitHub Actions failures or
            monitoring alerts arrive.
          </p>
        </div>
        <Button variant="primary" onClick={() => setCreateOpen(true)}>
          <Plus className="w-4 h-4" /> New Rule
        </Button>
      </div>

      {!settings.approvalApiKey && (
        <Card className="p-4 bg-amber-50/70 border-amber-200 flex items-center justify-between gap-3 flex-wrap">
          <p className="text-xs text-amber-900">
            Creating, toggling, or deleting rules requires your Approval Bearer API Key when auth is
            enabled on the backend.
          </p>
          <Link to="/settings">
            <Button size="sm" variant="outline">
              Set Key
            </Button>
          </Link>
        </Card>
      )}

      {rulesQuery.isError && (
        <ErrorState message={rulesQuery.error.message} onRetry={() => void rulesQuery.refetch()} />
      )}

      <Card className="overflow-hidden">
        {rulesQuery.isLoading ? (
          <div className="p-5 space-y-3">
            {[1, 2, 3].map((i) => (
              <Skeleton key={i} className="h-14 w-full" />
            ))}
          </div>
        ) : (rulesQuery.data ?? []).length === 0 ? (
          <EmptyState
            icon={<Zap className="w-5 h-5" />}
            title="No automation rules configured."
            description="Create a rule to automatically investigate failed GitHub Actions workflows or monitoring alerts."
            action={
              <Button variant="primary" size="sm" onClick={() => setCreateOpen(true)}>
                <Plus className="w-3.5 h-3.5" /> Create First Rule
              </Button>
            }
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-sm">
              <thead>
                <tr className="bg-[#F8FAFC] border-b border-[#E2E8F0] text-[11px] font-semibold uppercase tracking-wider text-[#64748B]">
                  <th className="py-3 px-4">Rule</th>
                  <th className="py-3 px-4">Trigger</th>
                  <th className="py-3 px-4">Repository / Service</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-4">Last Execution</th>
                  <th className="py-3 px-4 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {(rulesQuery.data ?? []).map((rule) => (
                  <tr key={rule.id} className="hover:bg-[#F8FAFC]">
                    <td className="py-3 px-4">
                      <p className="font-semibold text-[#0F172A]">{rule.name}</p>
                      <p className="text-[11px] text-[#64748B]">Action: {rule.action}</p>
                    </td>
                    <td className="py-3 px-4">
                      <Badge tone="blue">{rule.event_source.replace(/_/g, " ")}</Badge>
                    </td>
                    <td className="py-3 px-4 font-mono text-xs text-[#334155]">
                      {rule.repo_or_service ?? "Any matching repo / service"}
                    </td>
                    <td className="py-3 px-4">
                      <Badge tone={rule.enabled ? "success" : "neutral"}>
                        {rule.enabled ? "Active" : "Disabled"}
                      </Badge>
                    </td>
                    <td className="py-3 px-4 text-xs text-[#64748B]">
                      {rule.last_run_at ? (
                        <div className="space-y-0.5">
                          <div className="flex items-center gap-1.5">
                            <span className="font-medium text-[#0F172A]">{rule.last_status}</span>
                            {rule.last_investigation_id && (
                              <Link
                                to={`/investigations/${rule.last_investigation_id}`}
                                className="font-mono text-[#2563EB] hover:underline"
                              >
                                {shortId(rule.last_investigation_id)}
                              </Link>
                            )}
                          </div>
                          <p className="text-[11px]">{formatTimestamp(rule.last_run_at)}</p>
                        </div>
                      ) : (
                        "Never executed"
                      )}
                    </td>
                    <td className="py-3 px-4 text-right whitespace-nowrap">
                      <div className="inline-flex items-center gap-1.5">
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={toggleMutation.isPending}
                          onClick={() =>
                            toggleMutation.mutate({ id: rule.id, enabled: !rule.enabled })
                          }
                        >
                          <Power className="w-3.5 h-3.5" />
                          {rule.enabled ? "Disable" : "Enable"}
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="text-[#DC2626] hover:bg-red-50"
                          onClick={() => setDeleteId(rule.id)}
                          aria-label={`Delete rule ${rule.name}`}
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New Automation Rule"
        description="Trigger an autonomous LangGraph investigation whenever a matching event arrives."
      >
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (!name.trim()) return;
            createMutation.mutate();
          }}
        >
          <div className="space-y-1.5">
            <label htmlFor="rule-name" className="text-xs font-semibold text-[#334155]">
              Rule Name *
            </label>
            <Input
              id="rule-name"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g., Auto-triage KrishiMitra CI failures"
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="rule-source" className="text-xs font-semibold text-[#334155]">
              Event Trigger
            </label>
            <Select
              id="rule-source"
              value={eventSource}
              onChange={(e) => setEventSource(e.target.value as AutomationEventSource)}
            >
              <option value="github_actions">GitHub Actions Failure</option>
              <option value="monitoring">Monitoring Alert</option>
              <option value="github_issue">GitHub Issue</option>
              <option value="all">All Supported Events</option>
            </Select>
          </div>
          <div className="space-y-1.5">
            <label htmlFor="rule-scope" className="text-xs font-semibold text-[#334155]">
              Repository or Service Filter (optional)
            </label>
            <Input
              id="rule-scope"
              value={repoOrService}
              onChange={(e) => setRepoOrService(e.target.value)}
              placeholder="Leave blank for all, or e.g. kushbharti/KrishiMitra-"
              className="font-mono text-xs"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={() => setCreateOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={createMutation.isPending || !name.trim()}>
              {createMutation.isPending ? "Creating…" : "Create Rule"}
            </Button>
          </div>
        </form>
      </Modal>

      <Modal
        open={deleteId !== null}
        onClose={() => setDeleteId(null)}
        title="Delete Automation Rule?"
        description="Matching future events will no longer be auto-triggered by this rule."
      >
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="outline" onClick={() => setDeleteId(null)}>
            Cancel
          </Button>
          <Button
            variant="danger"
            disabled={deleteMutation.isPending || !deleteId}
            onClick={() => deleteId && deleteMutation.mutate(deleteId)}
          >
            {deleteMutation.isPending ? "Deleting…" : "Confirm Delete"}
          </Button>
        </div>
      </Modal>
    </div>
  );
}
