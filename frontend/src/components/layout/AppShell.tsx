import { useEffect, useState, type ReactNode } from "react";
import { NavLink, useLocation, Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import {
  Activity,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  FileText,
  Inbox,
  LayoutDashboard,
  Menu,
  Plug,
  PlusCircle,
  Search,
  Settings,
  ShieldCheck,
  User,
  X,
  Zap,
} from "lucide-react";
import { useAuth } from "../../lib/auth";
import { cn } from "../../lib/utils";
import { BrandMark } from "./BrandMark";
import { CommandPalette } from "./CommandPalette";

const NAV_ITEMS = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/investigations", label: "Investigations", icon: ShieldCheck, end: true },
  { to: "/investigations/new", label: "New Investigation", icon: PlusCircle },
  { to: "/events", label: "Incoming Events", icon: Inbox },
  { to: "/automation", label: "Automation Rules", icon: Zap },
  { to: "/integrations", label: "Integrations", icon: Plug },
  { to: "/reports", label: "Reports", icon: FileText },
  { to: "/knowledge-base", label: "Knowledge Base", icon: BookOpen },
  { to: "/activity", label: "Activity", icon: Activity },
  { to: "/settings", label: "Settings", icon: Settings },
];

const ROUTE_TITLES: Array<{ match: (p: string) => boolean; title: string; crumb: string }> = [
  { match: (p) => p === "/", title: "Overview", crumb: "Dashboard" },
  { match: (p) => p === "/investigations/new", title: "New Investigation", crumb: "Investigations / Manual" },
  { match: (p) => p === "/investigations", title: "Investigations", crumb: "Investigations" },
  { match: (p) => p.startsWith("/investigations/"), title: "Investigation Workspace", crumb: "Investigations / Detail" },
  { match: (p) => p === "/events", title: "Incoming Events", crumb: "Webhooks & Alerts" },
  { match: (p) => p === "/automation", title: "Automation Rules", crumb: "Triggers & Actions" },
  { match: (p) => p === "/integrations", title: "Integrations", crumb: "Connections & Health" },
  { match: (p) => p === "/reports", title: "Reports", crumb: "Reports" },
  { match: (p) => p === "/knowledge-base", title: "Knowledge Base", crumb: "RAG Documents" },
  { match: (p) => p === "/activity", title: "Activity", crumb: "Audit Log" },
  { match: (p) => p === "/settings", title: "Settings", crumb: "Configuration" },
];

export function AppShell({ children }: { children: ReactNode }) {
  const { api, settings } = useAuth();
  const location = useLocation();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);

  const healthQuery = useQuery({
    queryKey: ["health", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.getHealth(signal),
    refetchInterval: 30_000,
    retry: 1,
  });

  const invQuery = useQuery({
    queryKey: ["investigations", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.listInvestigations(undefined, 100, signal),
    refetchInterval: (query) => {
      const hasActive = query.state.data?.some(
        (i) => i.status === "queued" || i.status === "running",
      );
      return hasActive ? 3_000 : false;
    },
  });

  const pendingCount =
    invQuery.data?.filter((item) => item.status === "awaiting_approval").length ?? 0;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  const currentMeta =
    ROUTE_TITLES.find((entry) => entry.match(location.pathname)) ?? ROUTE_TITLES[0];

  const renderNavLinks = (isCollapsed: boolean) => (
    <nav className="flex flex-col gap-1 px-2" aria-label="Main navigation">
      {NAV_ITEMS.map((item) => {
        const Icon = item.icon;
        const showPending = item.to === "/investigations" && pendingCount > 0;
        return (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            title={isCollapsed ? item.label : undefined}
            className={({ isActive }) =>
              cn(
                "relative flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2563EB]/40",
                isActive
                  ? "text-[#2563EB]"
                  : "text-[#64748B] hover:text-[#0F172A] hover:bg-slate-100/80",
                isCollapsed && "justify-center px-2",
              )
            }
          >
            {({ isActive }) => (
              <>
                {isActive && (
                  <motion.span
                    layoutId={isCollapsed ? "active-nav-collapsed" : "active-nav"}
                    transition={{ type: "spring", stiffness: 420, damping: 34 }}
                    className="absolute inset-0 rounded-lg bg-gradient-to-r from-blue-50 to-violet-50 border border-blue-200/70 -z-10"
                  />
                )}
                <Icon className="w-[18px] h-[18px] shrink-0" />
                {!isCollapsed && <span className="truncate">{item.label}</span>}
                {!isCollapsed && showPending && (
                  <span className="ml-auto inline-flex items-center justify-center rounded-full bg-amber-100 text-amber-800 px-1.5 py-0.5 text-[10px] font-bold">
                    {pendingCount}
                  </span>
                )}
              </>
            )}
          </NavLink>
        );
      })}
    </nav>
  );

  return (
    <div className="min-h-screen flex bg-[#F8FAFC] text-[#0F172A]">
      {/* Desktop Sidebar */}
      <aside
        className={cn(
          "hidden lg:flex flex-col shrink-0 bg-white border-r border-[#E2E8F0] sticky top-0 h-screen transition-[width] duration-200 no-print",
          collapsed ? "w-[72px]" : "w-[248px]",
        )}
      >
        <div className={cn("h-16 flex items-center gap-2.5 px-4 border-b border-[#E2E8F0]", collapsed && "justify-center px-2")}>
          <BrandMark size={30} />
          {!collapsed && (
            <div className="min-w-0">
              <p className="text-[15px] font-bold tracking-tight text-[#0F172A] leading-tight">
                IncidentIQ
              </p>
              <p className="text-[11px] text-[#64748B] truncate">Evidence Triage</p>
            </div>
          )}
        </div>

        <div className="flex-1 py-4 overflow-y-auto">{renderNavLinks(collapsed)}</div>

        <div className="p-2 border-t border-[#E2E8F0]">
          <button
            type="button"
            onClick={() => setCollapsed((prev) => !prev)}
            className="w-full flex items-center justify-center gap-2 rounded-lg py-2 text-xs font-medium text-[#64748B] hover:bg-slate-100 hover:text-[#0F172A] transition-colors cursor-pointer"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {collapsed ? <ChevronRight className="w-4 h-4" /> : <ChevronLeft className="w-4 h-4" />}
            {!collapsed && <span>Collapse sidebar</span>}
          </button>
        </div>
      </aside>

      {/* Mobile Drawer */}
      <AnimatePresence>
        {mobileOpen && (
          <div className="fixed inset-0 z-50 lg:hidden flex no-print" role="dialog" aria-modal="true" aria-label="Mobile navigation">
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              className="fixed inset-0 bg-slate-900/35"
              onClick={() => setMobileOpen(false)}
            />
            <motion.aside
              initial={{ x: -260 }}
              animate={{ x: 0 }}
              exit={{ x: -260 }}
              transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
              className="relative z-10 w-[260px] bg-white border-r border-[#E2E8F0] h-full flex flex-col shadow-xl"
            >
              <div className="h-16 flex items-center justify-between px-4 border-b border-[#E2E8F0]">
                <div className="flex items-center gap-2.5">
                  <BrandMark size={28} />
                  <span className="font-bold text-[#0F172A]">IncidentIQ</span>
                </div>
                <button
                  type="button"
                  onClick={() => setMobileOpen(false)}
                  className="p-1.5 rounded-lg text-[#64748B] hover:bg-slate-100"
                  aria-label="Close navigation menu"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
              <div className="py-4 flex-1 overflow-y-auto">{renderNavLinks(false)}</div>
            </motion.aside>
          </div>
        )}
      </AnimatePresence>

      {/* Main Column */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Glass Top Navigation */}
        <header className="sticky top-0 z-30 h-16 glass-surface border-b px-4 sm:px-6 flex items-center justify-between gap-3 no-print">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="lg:hidden p-2 rounded-lg text-[#475569] hover:bg-slate-100 cursor-pointer"
              aria-label="Open navigation menu"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="min-w-0">
              <p className="text-[11px] font-medium text-[#64748B] hidden sm:block truncate">
                IncidentIQ / {currentMeta.crumb}
              </p>
              <h1 className="text-[15px] font-semibold text-[#0F172A] truncate leading-tight">
                {currentMeta.title}
              </h1>
            </div>
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              className="hidden sm:inline-flex items-center gap-2 h-9 px-3 rounded-lg border border-[#E2E8F0] bg-white/80 text-xs text-[#64748B] hover:border-[#CBD5E1] hover:text-[#0F172A] transition-colors cursor-pointer"
            >
              <Search className="w-3.5 h-3.5" />
              <span>Search…</span>
              <kbd className="font-mono text-[10px] bg-slate-100 border border-[#E2E8F0] rounded px-1 py-0.5">
                Ctrl K
              </kbd>
            </button>

            <div
              className="inline-flex items-center gap-1.5 h-9 px-2.5 rounded-lg border border-[#E2E8F0] bg-white/80 text-xs font-medium"
              title={
                healthQuery.isSuccess
                  ? `Connected to ${settings.apiBaseUrl}`
                  : "Backend unreachable"
              }
            >
              <span
                className={cn(
                  "w-2 h-2 rounded-full",
                  healthQuery.isSuccess
                    ? "bg-[#059669]"
                    : healthQuery.isLoading
                      ? "bg-amber-400"
                      : "bg-[#DC2626]",
                )}
              />
              <span className="hidden md:inline text-[#334155]">
                {healthQuery.isSuccess
                  ? "Connected"
                  : healthQuery.isLoading
                    ? "Checking…"
                    : "Offline"}
              </span>
            </div>

            <Link
              to="/settings"
              className="inline-flex items-center gap-1.5 h-9 px-2.5 rounded-lg border border-[#E2E8F0] bg-white/80 text-xs font-medium text-[#334155] hover:bg-slate-50 transition-colors"
              title="Reviewer settings"
            >
              <User className="w-3.5 h-3.5 text-[#64748B]" />
              <span className="hidden md:inline max-w-[96px] truncate">
                {settings.reviewerId}
              </span>
            </Link>
          </div>
        </header>

        <main className="flex-1 w-full max-w-[1320px] mx-auto px-4 sm:px-6 lg:px-8 py-6">
          {children}
        </main>
      </div>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        investigations={invQuery.data ?? []}
      />
    </div>
  );
}
