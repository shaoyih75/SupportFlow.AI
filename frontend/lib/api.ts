// Frontend/backend boundary. Every page gets data through these functions.
// Everything comes from FastAPI; the Assistant's answer there is still mock.
//
// Auth: every request carries `Authorization: Bearer <token>`. The UI may hide buttons a role
// can't use, but the backend re-checks every request: the frontend is never the security boundary.

import { clearAccessToken, getAccessToken, redirectToLogin } from "./auth";
import type {
  AssistantAnswer,
  Document,
  DocumentStatus,
  Page,
  Ticket,
  TicketCreate,
  TicketPriority,
  TicketUpdate,
  TicketStatus,
  User,
  Workspace,
} from "./types";

// "/api" goes through the Next.js proxy (next.config.ts). Override with NEXT_PUBLIC_API_URL.
const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "/api";

// ---------- errors ----------

export type FieldErrors = Record<string, string>;

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public fieldErrors: FieldErrors = {},
    public requestId: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }

  // Parses the backend's unified body: { error: { code, message, details?, request_id? } }
  static async fromResponse(response: Response): Promise<ApiError> {
    const body = await response.json().catch(() => null);
    const error = body?.error;
    const fieldErrors: FieldErrors = {};
    for (const d of error?.details ?? []) fieldErrors[d.field] = d.message;
    return new ApiError(
      response.status,
      error?.code ?? `HTTP_${response.status}`,
      error?.message ?? response.statusText,
      fieldErrors,
      error?.request_id ?? response.headers.get("X-Request-ID"),
    );
  }
}

// Human messages per status, so 401 / 403 / 404 never all look like "something broke".
const STATUS_MESSAGES: Record<number, string> = {
  401: "Your session has expired. Please log in again.",
  403: "You do not have permission for this action.",
  404: "Not found, or not visible to you.",
};

type RequestOptions = RequestInit & { auth?: boolean };

async function request<T>(path: string, { auth = true, ...init }: RequestOptions = {}): Promise<T> {
  const token = auth ? getAccessToken() : null;
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...init.headers,
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
    });
  } catch {
    throw new ApiError(0, "NETWORK_ERROR", "Cannot reach the API server. Is FastAPI running?");
  }

  if (!response.ok) {
    const error = await ApiError.fromResponse(response);
    if (response.status === 401 && auth) {
      // No trusted identity: drop the stale token and send the user to log in.
      clearAccessToken();
      redirectToLogin();
    }
    throw error;
  }
  if (response.status === 204) return undefined as T;
  return response.json();
}

// What to show the user. The backend's own message stays on error.message for debugging.
export function describeError(error: unknown): string {
  if (error instanceof ApiError) return STATUS_MESSAGES[error.status] ?? error.message;
  return error instanceof Error ? error.message : "Something went wrong";
}

// ---------- snake_case JSON → camelCase types ----------

type WorkspaceJson = { id: string; name: string; role: Workspace["role"]; member_count: number };
type TicketJson = {
  id: string;
  workspace_id: string;
  subject: string;
  status: TicketStatus;
  priority: TicketPriority;
  created_at: string;
};
type PageJson<T> = { items: T[]; page: number; page_size: number; total: number };

const toWorkspace = (w: WorkspaceJson): Workspace => ({
  id: w.id,
  name: w.name,
  role: w.role,
  memberCount: w.member_count,
});

const toTicket = (t: TicketJson): Ticket => ({
  id: t.id,
  workspaceId: t.workspace_id,
  subject: t.subject,
  status: t.status,
  priority: t.priority,
  createdAt: t.created_at,
});

// ---------- auth ----------

type UserJson = { id: string; name: string; email: string };

export async function login(email: string, password: string): Promise<string> {
  // auth: false — no token yet, and a 401 here means "wrong password", not "session expired".
  const data = await request<{ access_token: string; token_type: string }>("/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
    auth: false,
  });
  return data.access_token;
}

export async function getMe(): Promise<User> {
  const u = await request<UserJson>("/auth/me");
  return { id: u.id, name: u.name, email: u.email };
}

// ---------- workspaces ----------

export async function getWorkspaces(): Promise<Workspace[]> {
  const data = await request<WorkspaceJson[]>("/workspaces");
  return data.map(toWorkspace);
}

// 403 when the current user has no ACTIVE membership; also returns the user's role here.
export async function getWorkspace(workspaceId: string): Promise<Workspace> {
  return toWorkspace(await request<WorkspaceJson>(`/workspaces/${workspaceId}`));
}

// ---------- tickets ----------

export type TicketQuery = {
  page?: number;
  pageSize?: number;
  status?: TicketStatus;
  priority?: TicketPriority;
};

export async function getTickets(workspaceId: string, query: TicketQuery = {}): Promise<Page<Ticket>> {
  const params = new URLSearchParams();
  if (query.page) params.set("page", String(query.page));
  if (query.pageSize) params.set("page_size", String(query.pageSize));
  if (query.status) params.set("status", query.status);
  if (query.priority) params.set("priority", query.priority);
  const qs = params.toString();

  const data = await request<PageJson<TicketJson>>(`/workspaces/${workspaceId}/tickets${qs ? `?${qs}` : ""}`);
  return { items: data.items.map(toTicket), page: data.page, pageSize: data.page_size, total: data.total };
}

// Ticket routes are nested under the workspace: the backend looks tickets up by
// (workspace_id, ticket_id), so a ticket can never be read through another workspace.
export async function getTicket(workspaceId: string, ticketId: string): Promise<Ticket> {
  return toTicket(await request<TicketJson>(`/workspaces/${workspaceId}/tickets/${ticketId}`));
}

// idempotencyKey identifies one "create" operation: reuse it when retrying, use a new one for a new
// ticket. The backend then never creates the same ticket twice, even if a response was lost.
export async function createTicket(
  workspaceId: string,
  input: TicketCreate,
  idempotencyKey: string,
): Promise<Ticket> {
  const data = await request<TicketJson>(`/workspaces/${workspaceId}/tickets`, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify(input),
  });
  return toTicket(data);
}

export async function updateTicket(workspaceId: string, ticketId: string, input: TicketUpdate): Promise<Ticket> {
  const data = await request<TicketJson>(`/workspaces/${workspaceId}/tickets/${ticketId}`, {
    method: "PATCH",
    body: JSON.stringify(input),
  });
  return toTicket(data);
}

export async function deleteTicket(workspaceId: string, ticketId: string): Promise<void> {
  await request<void>(`/workspaces/${workspaceId}/tickets/${ticketId}`, { method: "DELETE" });
}

// ---------- documents ----------

type DocumentJson = {
  id: string;
  workspace_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  status: DocumentStatus;
  created_at: string;
  uploaded_at: string | null;
};

const toDocument = (d: DocumentJson): Document => ({
  id: d.id,
  workspaceId: d.workspace_id,
  filename: d.filename,
  contentType: d.content_type,
  sizeBytes: d.size_bytes,
  status: d.status,
  createdAt: d.created_at,
  uploadedAt: d.uploaded_at,
});

// Same rules as the backend (it re-checks everything): checking here just fails fast, before any request.
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
const UPLOAD_TYPES: Record<string, string> = { pdf: "application/pdf", txt: "text/plain", md: "text/markdown" };
export const UPLOAD_ACCEPT = ".pdf,.txt,.md";

export function uploadContentType(filename: string): string | null {
  const ext = filename.split(".").pop()?.toLowerCase() ?? "";
  return filename.includes(".") ? (UPLOAD_TYPES[ext] ?? null) : null;
}

export async function getDocuments(workspaceId: string): Promise<Document[]> {
  const data = await request<DocumentJson[]>(`/workspaces/${workspaceId}/documents`);
  return data.map(toDocument);
}

export async function getDownloadUrl(workspaceId: string, documentId: string): Promise<string> {
  const data = await request<{ url: string }>(`/workspaces/${workspaceId}/documents/${documentId}/download-url`);
  return data.url;
}

export type UploadStep = "init" | "upload" | "verify";

type UploadInitJson = {
  document: DocumentJson;
  upload: { url: string; fields: Record<string, string> };
  expires_in: number;
};

// The three-step upload. Only step 2 carries the file, and it goes to S3, not to our API.
export async function uploadDocument(
  workspaceId: string,
  file: File,
  onProgress: (step: UploadStep, percent: number) => void,
): Promise<Document> {
  const contentType = uploadContentType(file.name);
  if (!contentType) throw new ApiError(400, "UNSUPPORTED_FILE_TYPE", "Only PDF, TXT and Markdown (.md) files are supported");
  if (file.size > MAX_UPLOAD_BYTES) throw new ApiError(422, "FILE_TOO_LARGE", "Files must be 10 MB or smaller");
  if (file.size === 0) throw new ApiError(422, "EMPTY_FILE", "The file is empty");

  // 1. upload-init: metadata only → PENDING row + presigned POST
  onProgress("init", 0);
  const init = await request<UploadInitJson>(`/workspaces/${workspaceId}/documents/upload-init`, {
    method: "POST",
    body: JSON.stringify({ filename: file.name, content_type: contentType, size_bytes: file.size }),
  });

  // 2. the bytes go straight to S3
  await postToS3(init.upload, file, contentType, (percent) => onProgress("upload", percent));

  // 3. upload-complete: the server checks S3 and marks the document UPLOADED
  onProgress("verify", 100);
  const done = await request<DocumentJson>(
    `/workspaces/${workspaceId}/documents/${init.document.id}/upload-complete`,
    { method: "POST" },
  );
  return toDocument(done);
}

// XMLHttpRequest instead of fetch: fetch cannot report upload progress.
function postToS3(
  upload: UploadInitJson["upload"],
  file: File,
  contentType: string,
  onPercent: (percent: number) => void,
): Promise<void> {
  const form = new FormData();
  for (const [key, value] of Object.entries(upload.fields)) form.append(key, value); // signed fields first
  form.append("file", new Blob([file], { type: contentType }), file.name); // the file must be last

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", upload.url);
    xhr.upload.onprogress = (e) => e.lengthComputable && onPercent(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) return resolve();
      // S3 answers errors in XML: <Error><Code>EntityTooLarge</Code><Message>…</Message></Error>
      const code = xhr.responseText.match(/<Code>(.*?)<\/Code>/)?.[1] ?? `S3_${xhr.status}`;
      const message = xhr.responseText.match(/<Message>(.*?)<\/Message>/)?.[1] ?? "Upload to storage failed";
      reject(new ApiError(xhr.status, code, message));
    };
    xhr.onerror = () => reject(new ApiError(0, "S3_UNREACHABLE", "Cannot reach file storage. Is S3 running (docker compose up)?"));
    xhr.send(form);
  });
}

// ---------- assistant (the backend's answer is still mock; its rate limit is real) ----------

type AnswerJson = { answer: string; citations: { document_id: string; filename: string }[] };

// 429 when asking too often, 503 while the backend cannot check the limit (Redis is down).
export async function askAssistant(workspaceId: string, question: string): Promise<AssistantAnswer> {
  const data = await request<AnswerJson>(`/workspaces/${workspaceId}/ai/answers`, {
    method: "POST",
    body: JSON.stringify({ question }),
  });
  return {
    answer: data.answer,
    citations: data.citations.map((c) => ({ documentId: c.document_id, documentTitle: c.filename })),
  };
}
