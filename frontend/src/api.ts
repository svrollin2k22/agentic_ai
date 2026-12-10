import type { Health, Job } from "./types";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiError("Cannot reach the backend. Is `uvicorn app.main:app` running on port 8000?", 0);
  }
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      // keep the status text
    }
    throw new ApiError(detail, response.status);
  }
  return (await response.json()) as T;
}

export const api = {
  health: () => request<Health>("/api/health"),
  job: (id: string) => request<Job>(`/api/jobs/${encodeURIComponent(id)}`),
  createJob: (file: File) => {
    const form = new FormData();
    form.append("image", file);
    return request<Job>("/api/jobs", { method: "POST", body: form });
  },
  retryBlender: (id: string) =>
    request<Job>(`/api/jobs/${encodeURIComponent(id)}/retry-blender`, { method: "POST" }),
};
