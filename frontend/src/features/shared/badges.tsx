import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Edit3,
  HelpCircle,
  Loader2,
  XCircle,
} from "lucide-react";
import { Badge } from "../../components/ui/primitives";
import type {
  ConfidenceLevel,
  InvestigationOutcome,
  InvestigationStatus,
} from "../../types/api";

export function StatusBadge({ status }: { status: InvestigationStatus }) {
  if (status === "published" || status === "approved") {
    return (
      <Badge tone="success">
        <CheckCircle2 className="w-3 h-3" /> {status.replace(/_/g, " ")}
      </Badge>
    );
  }
  if (status === "awaiting_approval") {
    return (
      <Badge tone="warning">
        <Clock className="w-3 h-3" /> awaiting approval
      </Badge>
    );
  }
  if (status === "edited") {
    return (
      <Badge tone="violet">
        <Edit3 className="w-3 h-3" /> edited
      </Badge>
    );
  }
  if (status === "rejected" || status === "failed") {
    return (
      <Badge tone="danger">
        <XCircle className="w-3 h-3" /> {status}
      </Badge>
    );
  }
  if (status === "running" || status === "queued") {
    return (
      <Badge tone="blue">
        <Loader2 className="w-3 h-3 iq-loader-spin" /> {status}
      </Badge>
    );
  }
  return (
    <Badge tone="neutral">
      <HelpCircle className="w-3 h-3" /> {status.replace(/_/g, " ")}
    </Badge>
  );
}

export function OutcomeBadge({ outcome }: { outcome: InvestigationOutcome }) {
  if (outcome === "completed") {
    return (
      <Badge tone="success">
        <CheckCircle2 className="w-3 h-3" /> completed
      </Badge>
    );
  }
  if (outcome === "inconclusive") {
    return (
      <Badge tone="warning">
        <AlertTriangle className="w-3 h-3" /> inconclusive
      </Badge>
    );
  }
  return (
    <Badge tone="danger">
      <XCircle className="w-3 h-3" /> failed
    </Badge>
  );
}

export function ConfidenceBadge({ confidence }: { confidence: ConfidenceLevel }) {
  const tone =
    confidence === "high"
      ? "success"
      : confidence === "medium"
        ? "blue"
        : confidence === "low"
          ? "warning"
          : "neutral";
  return <Badge tone={tone}>{confidence} conf</Badge>;
}

export function SourceBadge({
  source,
}: {
  source: "github" | "logs" | "health" | "config" | "docs";
}) {
  const tone =
    source === "config"
      ? "violet"
      : source === "logs"
        ? "warning"
        : source === "health"
          ? "success"
          : source === "github"
            ? "blue"
            : "neutral";
  return (
    <Badge tone={tone} className="uppercase tracking-wider">
      {source}
    </Badge>
  );
}
