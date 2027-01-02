import type { DocInfo, DocSummary, Health, Hit, OpResult, PageModel, Plan, PlanItem, Preview, Rect4 } from "./types";

export const API = (process.env.NEXT_PUBLIC_API_URL ?? "").replace(/\/$/, "");

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  let r: Response;
  try {
    r = await fetch(API + path, init);
  } catch {
    throw new ApiError("The server cannot be reached. Check that the backend is running.", 0);
  }
  if (!r.ok) {
    const d = await r.json().catch(() => null);
    throw new ApiError(typeof d?.detail === "string" ? d.detail : `The request failed (${r.status})`, r.status);
  }
  return r.json() as Promise<T>;
}
const post = <T,>(p: string, body?: unknown) => req<T>(p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });
const form = <T,>(p: string, data: Record<string, string | Blob>, name = "file") => {
  const f = new FormData();
  for (const [k, v] of Object.entries(data)) v instanceof Blob ? f.append(k, v, (v as File).name || name) : f.append(k, v);
  return req<T>(p, { method: "POST", body: f });
};
const u = (id: string) => `/api/docs/${id}`;

export const api = {
  health: () => req<Health>("/api/health"),
  upload: (file: File) => form<DocSummary>("/api/docs", { file }),
  get: (id: string) => req<DocSummary>(u(id)),
  close: (id: string) => req(u(id), { method: "DELETE" }),
  rename: (id: string, name: string) => req<{ name: string }>(u(id), { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) }),
  unlock: (id: string, password: string) => post<DocSummary>(`${u(id)}/unlock`, { password }),
  op: (id: string, op: string, params: object, rev: number) => post<OpResult>(`${u(id)}/ops`, { op, params, rev }),
  undo: (id: string) => post<OpResult>(`${u(id)}/undo`),
  redo: (id: string) => post<OpResult>(`${u(id)}/redo`),
  asset: (id: string, file: Blob, name = "file") => form<{ id: string; name: string }>(`${u(id)}/assets`, { file }, name),
  font: (id: string, file: File) => form<{ family: string }>(`${u(id)}/fonts`, { file }),
  page: (id: string, n: number) => req<PageModel>(`${u(id)}/pages/${n}`),
  info: (id: string) => req<DocInfo>(`${u(id)}/info`),
  search: (id: string, q: string, cs: boolean, whole: boolean) => req<{ total: number; hits: Hit[] }>(`${u(id)}/search?${new URLSearchParams({ q, case: String(cs), whole: String(whole) })}`),
  region: (id: string, page: number, rect: Rect4, lang: string) => post<{ text: string; style: { color: string; size: number; bold: boolean } | null }>(`${u(id)}/region`, { page, rect, lang }),
  validate: (id: string) => req<any>(`${u(id)}/validate`),
  signatures: (id: string) => req<any[]>(`${u(id)}/signatures`),
  export: (id: string, body: object) => post<{ url: string; size: number; original_size: number; signature_warning: boolean }>(`${u(id)}/export`, body),
  extract: (id: string, groups: number[][]) => post<{ url: string }>(`${u(id)}/extract`, { groups }),
  sign: (id: string, d: Record<string, string | Blob>) => form<{ url: string; signer: string }>(`${u(id)}/sign`, d),
  share: (id: string, hours: number) => post<{ path: string; expires: number }>(`${u(id)}/share`, { hours }),
  plan: (id: string, body: object) => post<Plan>(`${u(id)}/ai/plan`, body),
  planPreview: (id: string, items: PlanItem[]) => post<Preview>(`${u(id)}/ai/preview`, { items }),
  planApply: (id: string, items: PlanItem[], label: string, rev: number) => post<OpResult>(`${u(id)}/ai/apply`, { items, label, rev }),
  fileUrl: (id: string, rev: number) => `${API}${u(id)}/file?rev=${rev}`,
  thumbUrl: (id: string, n: number, pid: number, v: number) => `${API}${u(id)}/pages/${n}/thumb?w=280&v=${pid * 100000 + v}`,
  imageUrl: (id: string, x: number, rev: number) => `${API}${u(id)}/images/${x}?r=${rev}`,
  attachmentUrl: (id: string, n: string) => `${API}${u(id)}/attachments?name=${encodeURIComponent(n)}`,
  originalUrl: (id: string) => `${API}${u(id)}/original`,
};

export function download(url: string) {
  const a = document.createElement("a");
  a.href = url.startsWith("http") ? url : API + url;
  a.download = "";
  document.body.append(a);
  a.click();
  a.remove();
}
