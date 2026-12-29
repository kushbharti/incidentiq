import { createContext, useContext, useMemo, useState, type ReactNode } from "react";
import { createEndpoints } from "./api/endpoints";

export interface AppSettings {
  apiBaseUrl: string;
  reviewerId: string;
  approvalApiKey: string;
}

interface AuthContextValue {
  settings: AppSettings;
  updateSettings: (next: AppSettings) => void;
  clearApprovalKey: () => void;
  api: ReturnType<typeof createEndpoints>;
}

const STORAGE_KEY = "incidentiq_session_settings";

function loadInitialSettings(): AppSettings {
  const defaultUrl =
    (import.meta.env.VITE_API_BASE_URL as string | undefined) || "http://127.0.0.1:8000";
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<AppSettings>;
      return {
        apiBaseUrl: parsed.apiBaseUrl?.trim() || defaultUrl,
        reviewerId: parsed.reviewerId?.trim() || "reviewer",
        approvalApiKey: parsed.approvalApiKey ?? "",
      };
    }
  } catch {
    // Ignore storage parse failures.
  }
  return { apiBaseUrl: defaultUrl, reviewerId: "reviewer", approvalApiKey: "" };
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [settings, setSettings] = useState<AppSettings>(loadInitialSettings);

  const updateSettings = (next: AppSettings) => {
    const normalized: AppSettings = {
      apiBaseUrl: next.apiBaseUrl.trim().replace(/\/+$/, "") || "http://127.0.0.1:8000",
      reviewerId: next.reviewerId.trim() || "reviewer",
      approvalApiKey: next.approvalApiKey.trim(),
    };
    setSettings(normalized);
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(normalized));
    } catch {
      // Ignore storage quota failures.
    }
  };

  const clearApprovalKey = () => {
    updateSettings({ ...settings, approvalApiKey: "" });
  };

  const api = useMemo(
    () =>
      createEndpoints({
        baseUrl: settings.apiBaseUrl,
        approvalApiKey: settings.approvalApiKey,
      }),
    [settings.apiBaseUrl, settings.approvalApiKey],
  );

  return (
    <AuthContext.Provider value={{ settings, updateSettings, clearApprovalKey, api }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
