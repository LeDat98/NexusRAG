import { handleUnauthorized, readSession } from "@/stores/authStore";

export const BASE_URL = import.meta.env.VITE_API_URL || "/api/v1";

/** Authorization header: the signed-in session (multi-user mode), else a
 * key from VITE_NEXUSRAG_API_KEY or localStorage "nexusrag_api_key". */
export function authHeaders(): Record<string, string> {
  let key: string | null = import.meta.env.VITE_NEXUSRAG_API_KEY || null;
  try {
    key = readSession() || localStorage.getItem("nexusrag_api_key") || key;
  } catch {
    /* storage unavailable */
  }
  return key ? { Authorization: `Bearer ${key}` } : {};
}

/** Error thrown for a non-2xx answer; keeps the HTTP status. */
export class ApiError extends Error {
  status: number;
  /** The response's ``detail`` when it is structured (e.g. a list of problems). */
  data?: unknown;
  constructor(message: string, status: number, data?: unknown) {
    super(message);
    this.status = status;
    this.data = data;
  }
}

/** Turns a failed response into an ApiError (and signs out on 401). */
export async function toApiError(response: Response, fallback = "Unknown error"): Promise<ApiError> {
  if (response.status === 401) handleUnauthorized();
  const body = await response.json().catch(() => ({ detail: fallback }));
  const structured = body.detail && typeof body.detail === "object" ? body.detail : undefined;
  const detail = typeof body.detail === "string" ? body.detail
    : typeof structured?.message === "string" ? structured.message : fallback;
  return new ApiError(detail || `API Error: ${response.status}`, response.status, structured);
}

class ApiClient {
  private async request<T>(path: string, options?: RequestInit): Promise<T> {
    const response = await fetch(`${BASE_URL}${path}`, {
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...authHeaders(),
        ...options?.headers,
      },
    });

    if (!response.ok) {
      throw await toApiError(response);
    }

    if (response.status === 204) {
      return undefined as T;
    }

    return response.json();
  }

  get<T>(path: string) {
    return this.request<T>(path, { method: "GET" });
  }

  /** Fetch a plain-text (or markdown) response as a string. */
  async getText(path: string): Promise<string> {
    const response = await fetch(`${BASE_URL}${path}`, { method: "GET", headers: authHeaders() });
    if (!response.ok) {
      throw await toApiError(response);
    }
    return response.text();
  }

  post<T>(path: string, data?: unknown) {
    return this.request<T>(path, {
      method: "POST",
      body: data ? JSON.stringify(data) : undefined,
    });
  }

  put<T>(path: string, data?: unknown) {
    return this.request<T>(path, {
      method: "PUT",
      body: data ? JSON.stringify(data) : undefined,
    });
  }

  patch<T>(path: string, data: unknown) {
    return this.request<T>(path, {
      method: "PATCH",
      body: JSON.stringify(data),
    });
  }

  delete(path: string) {
    return this.request(path, { method: "DELETE" });
  }

  async downloadFile(path: string, filename: string): Promise<void> {
    const response = await fetch(`${BASE_URL}${path}`, { headers: authHeaders() });

    if (!response.ok) {
      throw await toApiError(response, "Download failed");
    }

    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  }

  async uploadFile<T>(path: string, file: File, customMetadata?: {key: string, value: string}[],
                      access?: "workspace" | "restricted"): Promise<T> {
    const formData = new FormData();
    formData.append("file", file);
    if (access) formData.append("access", access);
    
    if (customMetadata && customMetadata.length > 0) {
      formData.append("custom_metadata", JSON.stringify(customMetadata));
    }

    const response = await fetch(`${BASE_URL}${path}`, {
      method: "POST",
      headers: authHeaders(),
      body: formData,
    });

    if (!response.ok) {
      throw await toApiError(response, "Upload failed");
    }

    return response.json();
  }
}

export const api = new ApiClient();
