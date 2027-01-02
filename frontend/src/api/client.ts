import type {
  ActivityReport,
  AppConfigResponse,
  Category,
  CategoryInput,
  CategoryPaths,
  Granularity,
  HealthResponse,
  PbMilestone,
  RunsReport,
  SyncResponse,
  TargetSplitsReport,
  TargetSplitsRequest,
} from "./types";

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") {
        detail = body.detail;
      } else if (body.detail) {
        detail = JSON.stringify(body.detail);
      }
    } catch {
      // ignore non-json error response
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export function fetchHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/api/health");
}

export function fetchAppConfig(): Promise<AppConfigResponse> {
  return requestJson<AppConfigResponse>("/api/config");
}

export function fetchCategories(): Promise<Category[]> {
  return requestJson<Category[]>("/api/categories");
}

export function validateCategoryPaths(
  instanceDir: string,
  pbArchiveDir: string | null
): Promise<CategoryPaths> {
  return requestJson<CategoryPaths>("/api/categories/validate-path", {
    method: "POST",
    body: JSON.stringify({
      instance_dir: instanceDir,
      pb_archive_dir: pbArchiveDir,
    }),
  });
}

export function createCategory(payload: CategoryInput): Promise<Category> {
  return requestJson<Category>("/api/categories", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateCategory(
  categoryId: string,
  payload: CategoryInput
): Promise<Category> {
  return requestJson<Category>(`/api/categories/${encodeURIComponent(categoryId)}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function deleteCategory(categoryId: string): Promise<{ deleted: string }> {
  return requestJson<{ deleted: string }>(
    `/api/categories/${encodeURIComponent(categoryId)}`,
    { method: "DELETE" }
  );
}

export function triggerSync(
  categoryIds?: string[] | null,
  fullRescan = false
): Promise<SyncResponse> {
  return requestJson<SyncResponse>("/api/sync", {
    method: "POST",
    body: JSON.stringify({
      category_ids: categoryIds ?? null,
      full_rescan: fullRescan,
    }),
  });
}

export function fetchCategoryPbs(categoryId: string): Promise<PbMilestone[]> {
  return requestJson<PbMilestone[]>(
    `/api/categories/${encodeURIComponent(categoryId)}/pbs`
  );
}

export function fetchActivity(
  categoryId: string,
  params: {
    granularity?: Granularity;
    startDate?: string;
    endDate?: string;
    recentRuns?: number;
  } = {}
): Promise<ActivityReport> {
  const qs = new URLSearchParams();
  if (params.granularity) qs.set("granularity", params.granularity);
  if (params.startDate) qs.set("start_date", params.startDate);
  if (params.endDate) qs.set("end_date", params.endDate);
  if (params.recentRuns) qs.set("recent_runs", String(params.recentRuns));
  const query = qs.toString();
  const suffix = query ? `?${query}` : "";
  return requestJson<ActivityReport>(
    `/api/categories/${encodeURIComponent(categoryId)}/activity${suffix}`
  );
}

export function fetchRuns(
  categoryId: string,
  params: {
    minStage?: string;
    startDate?: string;
    endDate?: string;
    recentRuns?: number;
    minWorldNum?: number;
    maxWorldNum?: number;
  } = {}
): Promise<RunsReport> {
  const qs = new URLSearchParams();
  if (params.minStage) qs.set("min_stage", params.minStage);
  if (params.startDate) qs.set("start_date", params.startDate);
  if (params.endDate) qs.set("end_date", params.endDate);
  if (params.recentRuns) qs.set("recent_runs", String(params.recentRuns));
  if (params.minWorldNum !== undefined) qs.set("min_world_num", String(params.minWorldNum));
  if (params.maxWorldNum !== undefined) qs.set("max_world_num", String(params.maxWorldNum));
  const query = qs.toString();
  const suffix = query ? `?${query}` : "";
  return requestJson<RunsReport>(
    `/api/categories/${encodeURIComponent(categoryId)}/runs${suffix}`
  );
}

export function fetchTargetSplits(
  categoryId: string,
  payload: TargetSplitsRequest
): Promise<TargetSplitsReport> {
  return requestJson<TargetSplitsReport>(
    `/api/categories/${encodeURIComponent(categoryId)}/target-splits`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}
