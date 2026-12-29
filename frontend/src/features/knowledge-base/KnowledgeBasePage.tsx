import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, FileUp, RefreshCw, Search } from "lucide-react";
import { Badge, Button, Card, Input, Select, Skeleton } from "../../components/ui/primitives";
import { EmptyState, ErrorState } from "../../components/feedback/States";
import { useToast } from "../../components/feedback/Toast";
import { ApiError } from "../../lib/api/client";
import { useAuth } from "../../lib/auth";
import type { RetrievedChunk } from "../../types/api";

export function KnowledgeBasePage() {
  const { api, settings } = useAuth();
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const fileRef = useRef<HTMLInputElement | null>(null);

  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [service, setService] = useState("general");
  const [docType, setDocType] = useState("runbook");
  const [dragging, setDragging] = useState(false);

  const [searchQ, setSearchQ] = useState("");
  const [searchResults, setSearchResults] = useState<RetrievedChunk[] | null>(null);
  const [searching, setSearching] = useState(false);

  const docsQuery = useQuery({
    queryKey: ["rag-documents", settings.apiBaseUrl],
    queryFn: ({ signal }) => api.listRagDocuments(signal),
  });

  const syncMutation = useMutation({
    mutationFn: () => api.ingestRagDocs(),
    onSuccess: (summary) => {
      notify(
        "success",
        "Knowledge base synced.",
        `${summary.total_chunks} chunks (${summary.backend})`,
      );
      void queryClient.invalidateQueries({ queryKey: ["rag-documents"] });
    },
    onError: (err) => {
      notify("error", "Sync failed", err instanceof ApiError ? err.message : "Failed to sync.");
    },
  });

  const uploadMutation = useMutation({
    mutationFn: () => {
      if (!file) throw new Error("Select a .md or .txt file first.");
      return api.uploadRagDocument({ file, title, service, docType });
    },
    onSuccess: (summary) => {
      setFile(null);
      setTitle("");
      if (fileRef.current) fileRef.current.value = "";
      notify(
        "success",
        "Document uploaded & indexed.",
        `${summary.total_chunks} total chunk(s) active.`,
      );
      void queryClient.invalidateQueries({ queryKey: ["rag-documents"] });
    },
    onError: (err) => {
      notify(
        "error",
        "Upload failed",
        err instanceof ApiError ? err.message : (err as Error).message,
      );
    },
  });

  const runSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQ.trim()) return;
    setSearching(true);
    try {
      const hits = await api.searchRagDocs(searchQ.trim(), 4);
      setSearchResults(hits);
    } catch (err) {
      notify("error", "Search failed", err instanceof ApiError ? err.message : "Failed to search.");
    } finally {
      setSearching(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-[#0F172A]">Knowledge Base (RAG)</h2>
          <p className="text-sm text-[#64748B]">
            Upload runbooks, ADRs, or post-mortems (.md / .txt). Secrets are redacted automatically
            before indexing into PostgreSQL pgvector + BM25.
          </p>
        </div>
        <Button
          variant="outline"
          disabled={syncMutation.isPending}
          onClick={() => syncMutation.mutate()}
        >
          <RefreshCw className={`w-4 h-4 ${syncMutation.isPending ? "iq-loader-spin" : ""}`} />
          Sync Index
        </Button>
      </div>

      {/* Upload Card */}
      <Card className="p-5 space-y-4">
        <h3 className="text-base font-semibold text-[#0F172A] flex items-center gap-2">
          <FileUp className="w-4 h-4 text-[#2563EB]" /> Upload Document
        </h3>

        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            const dropped = e.dataTransfer.files?.[0];
            if (dropped) setFile(dropped);
          }}
          onClick={() => fileRef.current?.click()}
          className={`rounded-xl border-2 border-dashed p-6 text-center cursor-pointer transition-colors ${
            dragging
              ? "border-[#2563EB] bg-blue-50/60"
              : "border-[#CBD5E1] bg-[#F8FAFC] hover:border-[#2563EB]/60"
          }`}
        >
          <input
            ref={fileRef}
            type="file"
            accept=".md,.txt"
            className="hidden"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
          <FileUp className="w-6 h-6 text-[#64748B] mx-auto mb-2" />
          <p className="text-sm font-medium text-[#0F172A]">
            {file ? file.name : "Drop a .md or .txt file here, or click to browse"}
          </p>
          <p className="text-xs text-[#64748B] mt-1">Max 512 KB · Automatically secret-redacted</p>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div className="space-y-1">
            <label htmlFor="kb-title" className="text-xs font-medium text-[#334155]">
              Title (optional)
            </label>
            <Input
              id="kb-title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g., MongoDB Atlas Runbook"
            />
          </div>
          <div className="space-y-1">
            <label htmlFor="kb-service" className="text-xs font-medium text-[#334155]">
              Service Tag
            </label>
            <Input
              id="kb-service"
              value={service}
              onChange={(e) => setService(e.target.value)}
              placeholder="e.g., krishimitra-api"
            />
          </div>
          <div className="space-y-1">
            <label htmlFor="kb-type" className="text-xs font-medium text-[#334155]">
              Document Type
            </label>
            <Select id="kb-type" value={docType} onChange={(e) => setDocType(e.target.value)}>
              <option value="runbook">Runbook</option>
              <option value="post_mortem">Post-Mortem</option>
              <option value="adr">ADR</option>
              <option value="doc">Architecture Doc</option>
            </Select>
          </div>
        </div>

        <Button
          variant="primary"
          disabled={!file || uploadMutation.isPending}
          onClick={() => uploadMutation.mutate()}
        >
          <FileUp className="w-4 h-4" />
          {uploadMutation.isPending ? "Uploading & Indexing…" : "Upload & Index"}
        </Button>
      </Card>

      {/* Hybrid Search Test */}
      <Card className="p-5 space-y-3">
        <h3 className="text-sm font-semibold text-[#0F172A] flex items-center gap-2">
          <Search className="w-4 h-4 text-[#7C3AED]" /> Test Hybrid Retrieval
        </h3>
        <form onSubmit={(e) => void runSearch(e)} className="flex gap-2">
          <Input
            value={searchQ}
            onChange={(e) => setSearchQ(e.target.value)}
            placeholder="Try: ConnectionTimeout PAYMENT_API_URL or ModuleNotFoundError"
          />
          <Button type="submit" variant="outline" disabled={searching}>
            {searching ? "Searching…" : "Search"}
          </Button>
        </form>
        {searchResults && (
          <div className="space-y-2 pt-1">
            {searchResults.length === 0 ? (
              <p className="text-xs text-[#64748B]">No matching chunks found.</p>
            ) : (
              searchResults.map((chunk) => (
                <div key={chunk.chunk_id} className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 text-xs">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <span className="font-mono font-semibold text-[#2563EB]">
                      {chunk.source_path}#{chunk.section}
                    </span>
                    <Badge tone="neutral">score {chunk.score}</Badge>
                  </div>
                  <p className="text-[#334155] mt-1.5 leading-relaxed">{chunk.content}</p>
                </div>
              ))
            )}
          </div>
        )}
      </Card>

      {/* Indexed Docs */}
      <Card className="overflow-hidden">
        <div className="px-5 py-4 border-b border-[#E2E8F0]">
          <h3 className="text-base font-semibold text-[#0F172A] flex items-center gap-2">
            <BookOpen className="w-4 h-4 text-[#059669]" /> Indexed Documents (
            {docsQuery.data?.length ?? 0})
          </h3>
        </div>
        {docsQuery.isLoading ? (
          <div className="p-5 space-y-2.5">
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
          </div>
        ) : docsQuery.isError ? (
          <div className="p-4">
            <ErrorState message={docsQuery.error.message} onRetry={() => void docsQuery.refetch()} />
          </div>
        ) : (docsQuery.data ?? []).length === 0 ? (
          <EmptyState
            icon={<BookOpen className="w-5 h-5" />}
            title="No indexed documents."
            description="Upload a runbook or ADR above to enrich investigations with historical context."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-sm">
              <thead>
                <tr className="bg-[#F8FAFC] border-b border-[#E2E8F0] text-[11px] font-semibold uppercase tracking-wider text-[#64748B]">
                  <th className="py-3 px-4">File</th>
                  <th className="py-3 px-4">Title</th>
                  <th className="py-3 px-4">Service</th>
                  <th className="py-3 px-4">Type</th>
                  <th className="py-3 px-4 text-right">Chunks</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {(docsQuery.data ?? []).map((doc) => (
                  <tr key={doc.source_path} className="hover:bg-[#F8FAFC]">
                    <td className="py-3 px-4 font-mono text-xs text-[#2563EB]">{doc.source_path}</td>
                    <td className="py-3 px-4 font-medium text-[#0F172A]">{doc.title}</td>
                    <td className="py-3 px-4">
                      <Badge tone="blue">{doc.service}</Badge>
                    </td>
                    <td className="py-3 px-4 text-xs text-[#64748B] capitalize">
                      {doc.doc_type.replace(/_/g, " ")}
                    </td>
                    <td className="py-3 px-4 text-right font-mono text-xs">{doc.chunk_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
