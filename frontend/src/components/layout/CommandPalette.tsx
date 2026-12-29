import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { AnimatePresence, motion } from "motion/react";
import {
  Activity,
  BookOpen,
  FileText,
  Inbox,
  LayoutDashboard,
  Plug,
  PlusCircle,
  Search,
  Settings,
  ShieldCheck,
  Zap,
} from "lucide-react";
import type { InvestigationResult } from "../../types/api";
import { shortId } from "../../lib/utils";

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  investigations: InvestigationResult[];
}

const STATIC_ACTIONS = [
  { label: "Overview Dashboard", to: "/", icon: LayoutDashboard, group: "Navigation" },
  { label: "All Investigations", to: "/investigations", icon: ShieldCheck, group: "Navigation" },
  { label: "New Investigation (Manual)", to: "/investigations/new", icon: PlusCircle, group: "Navigation" },
  { label: "Incoming Events", to: "/events", icon: Inbox, group: "Navigation" },
  { label: "Automation Rules", to: "/automation", icon: Zap, group: "Navigation" },
  { label: "Integrations & Health", to: "/integrations", icon: Plug, group: "Navigation" },
  { label: "Reports", to: "/reports", icon: FileText, group: "Navigation" },
  { label: "Knowledge Base (RAG Docs)", to: "/knowledge-base", icon: BookOpen, group: "Navigation" },
  { label: "Activity Log", to: "/activity", icon: Activity, group: "Navigation" },
  { label: "Settings & Auth", to: "/settings", icon: Settings, group: "Navigation" },
];

export function CommandPalette({ open, onClose, investigations }: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const navigate = useNavigate();

  useEffect(() => {
    if (!open) setQuery("");
  }, [open]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && open) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const navItems = STATIC_ACTIONS.filter((a) => !q || a.label.toLowerCase().includes(q));
    const invItems = investigations
      .filter(
        (inv) =>
          !q ||
          inv.investigation_id.toLowerCase().includes(q) ||
          inv.status.toLowerCase().includes(q) ||
          inv.outcome.toLowerCase().includes(q) ||
          (inv.report?.summary ?? "").toLowerCase().includes(q),
      )
      .slice(0, 6);
    return { navItems, invItems };
  }, [query, investigations]);

  const go = (to: string) => {
    navigate(to);
    onClose();
  };

  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-50 flex items-start justify-center pt-[14vh] px-4" role="dialog" aria-modal="true" aria-label="Command palette">
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 bg-slate-900/30 backdrop-blur-[2px]"
            onClick={onClose}
          />
          <motion.div
            initial={{ opacity: 0, scale: 0.96, y: -6 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.97, y: -6 }}
            transition={{ duration: 0.16 }}
            className="relative z-10 w-full max-w-xl rounded-2xl border shadow-2xl glass-surface bg-white/95 overflow-hidden"
          >
            <div className="flex items-center gap-3 px-4 py-3 border-b border-[#E2E8F0]">
              <Search className="w-4 h-4 text-[#64748B]" />
              <input
                autoFocus
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Jump to a page or search investigations by ID, status, or summary…"
                className="flex-1 bg-transparent text-sm text-[#0F172A] placeholder:text-[#94A3B8] focus:outline-none"
              />
              <kbd className="text-[11px] font-mono text-[#64748B] bg-slate-100 border border-[#E2E8F0] rounded px-1.5 py-0.5">
                ESC
              </kbd>
            </div>
            <div className="max-h-80 overflow-y-auto p-2 space-y-2">
              {filtered.navItems.length > 0 && (
                <div>
                  <p className="px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-[#94A3B8]">
                    Navigation
                  </p>
                  {filtered.navItems.map((item) => {
                    const Icon = item.icon;
                    return (
                      <button
                        key={item.to}
                        type="button"
                        onClick={() => go(item.to)}
                        className="w-full flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-sm text-[#0F172A] hover:bg-blue-50 hover:text-[#2563EB] transition-colors cursor-pointer"
                      >
                        <Icon className="w-4 h-4 text-[#64748B]" />
                        {item.label}
                      </button>
                    );
                  })}
                </div>
              )}

              {filtered.invItems.length > 0 && (
                <div>
                  <p className="px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-[#94A3B8]">
                    Recent Investigations
                  </p>
                  {filtered.invItems.map((inv) => (
                    <button
                      key={inv.investigation_id}
                      type="button"
                      onClick={() => go(`/investigations/${inv.investigation_id}`)}
                      className="w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-lg text-left hover:bg-slate-100 transition-colors cursor-pointer"
                    >
                      <div className="min-w-0">
                        <span className="font-mono text-xs text-[#2563EB] font-medium">
                          {shortId(inv.investigation_id)}
                        </span>
                        <span className="text-xs text-[#64748B] ml-2 truncate">
                          {inv.report?.summary?.slice(0, 56) || inv.outcome}
                        </span>
                      </div>
                      <span className="text-[11px] capitalize text-[#64748B] shrink-0">
                        {inv.status.replace(/_/g, " ")}
                      </span>
                    </button>
                  ))}
                </div>
              )}

              {filtered.navItems.length === 0 && filtered.invItems.length === 0 && (
                <p className="text-center text-sm text-[#64748B] py-8">No matching results.</p>
              )}
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
}
