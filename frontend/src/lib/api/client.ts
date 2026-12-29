export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export interface RequestConfig {
  baseUrl: string;
  approvalApiKey?: string;
}

export async function apiRequest<T>(
  config: RequestConfig,
  path: string,
  options: RequestInit = {},
  requireAuth = false,
): Promise<T> {
  const cleanBase = config.baseUrl.replace(/\/+$/, "");
  const headers = new Headers(options.headers);
  if (!(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (requireAuth && config.approvalApiKey?.trim()) {
    headers.set("Authorization", `Bearer ${config.approvalApiKey.trim()}`);
  }

  let response: Response;
  try {
    response = await fetch(`${cleanBase}${path}`, { ...options, headers });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiError(
      0,
      "network_error",
      `Cannot connect to backend at ${cleanBase}. Confirm the FastAPI server is running.`,
    );
  }

  if (!response.ok) {
    let code = "http_error";
    let message = `Request failed with HTTP ${response.status}.`;
    try {
      const body = await response.json();
      if (body?.error?.message) {
        message = String(body.error.message);
        code = String(body.error.code ?? code);
      } else if (typeof body?.detail === "string") {
        message = body.detail;
      }
    } catch {
      // Fallback to default message.
    }
    throw new ApiError(response.status, code, message);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}
