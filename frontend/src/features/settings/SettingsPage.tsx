import { useState } from "react";
import { CheckCircle2, Eye, EyeOff, KeyRound, Trash2 } from "lucide-react";
import { Button, Card, Input } from "../../components/ui/primitives";
import { useToast } from "../../components/feedback/Toast";
import { useAuth } from "../../lib/auth";
import { createEndpoints } from "../../lib/api/endpoints";

export function SettingsPage() {
  const { settings, updateSettings, clearApprovalKey } = useAuth();
  const { notify } = useToast();

  const [apiBaseUrl, setApiBaseUrl] = useState(settings.apiBaseUrl);
  const [reviewerId, setReviewerId] = useState(settings.reviewerId);
  const [approvalApiKey, setApprovalApiKey] = useState(settings.approvalApiKey);
  const [showKey, setShowKey] = useState(false);
  const [testing, setTesting] = useState(false);

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    updateSettings({ apiBaseUrl, reviewerId, approvalApiKey });
    notify("success", "Settings saved.", "Stored securely in sessionStorage for this tab.");
  };

  const handleTest = async () => {
    setTesting(true);
    try {
      const tempApi = createEndpoints({ baseUrl: apiBaseUrl, approvalApiKey });
      const res = await tempApi.getHealth();
      notify("success", "Backend reachable", `${res.service} v${res.version} (${res.environment})`);
    } catch (err) {
      notify("error", "Connection failed", (err as Error).message);
    } finally {
      setTesting(false);
    }
  };

  return (
    <div className="max-w-2xl space-y-5">
      <div>
        <h2 className="text-xl font-bold tracking-tight text-[#0F172A]">Settings</h2>
        <p className="text-sm text-[#64748B]">
          Configure backend connectivity and reviewer credentials. OpenRouter and GitHub secrets
          remain strictly on the backend server.
        </p>
      </div>

      <Card className="p-6">
        <form onSubmit={handleSave} className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="st-url" className="text-xs font-semibold text-[#334155]">
              FastAPI Backend URL
            </label>
            <Input
              id="st-url"
              type="url"
              value={apiBaseUrl}
              onChange={(e) => setApiBaseUrl(e.target.value)}
              placeholder="http://127.0.0.1:8000"
              required
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="st-rev" className="text-xs font-semibold text-[#334155]">
              Reviewer Identity
            </label>
            <Input
              id="st-rev"
              value={reviewerId}
              onChange={(e) => setReviewerId(e.target.value)}
              placeholder="e.g., kush"
              required
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="st-key" className="text-xs font-semibold text-[#334155] flex items-center gap-1.5">
              <KeyRound className="w-3.5 h-3.5" /> Approval Bearer API Key
            </label>
            <div className="flex gap-2">
              <Input
                id="st-key"
                type={showKey ? "text" : "password"}
                value={approvalApiKey}
                onChange={(e) => setApprovalApiKey(e.target.value)}
                placeholder="Matches APPROVAL_API_KEY in backend .env"
              />
              <Button variant="outline" onClick={() => setShowKey((p) => !p)} aria-label="Toggle key visibility">
                {showKey ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </Button>
            </div>
            <p className="text-[11px] text-[#64748B]">
              Stored only in this browser tab&apos;s sessionStorage and sent exclusively to approval
              endpoints.
            </p>
          </div>

          <div className="flex flex-wrap gap-2.5 pt-2">
            <Button type="submit" variant="primary">
              <CheckCircle2 className="w-4 h-4" /> Save Settings
            </Button>
            <Button type="button" variant="outline" disabled={testing} onClick={() => void handleTest()}>
              {testing ? "Testing…" : "Test Connection"}
            </Button>
            {settings.approvalApiKey && (
              <Button
                type="button"
                variant="ghost"
                onClick={() => {
                  clearApprovalKey();
                  setApprovalApiKey("");
                  notify("info", "Approval key cleared.");
                }}
              >
                <Trash2 className="w-4 h-4" /> Clear Key
              </Button>
            )}
          </div>
        </form>
      </Card>
    </div>
  );
}
