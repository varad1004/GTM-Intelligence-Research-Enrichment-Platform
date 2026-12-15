import type {
  EnrichmentJobResponse,
  EntityEvidenceResponse,
  EntityScoreResponse,
  HealthStatus,
  ResearchJobListResponse,
  ResearchJobResponse,
  ResearchResultsResponse,
} from '../types/api';

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL?.replace(/\/+$/, '') || 'http://127.0.0.1:8000';

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
        ...init?.headers,
      },
    });
  } catch {
    throw new Error(`Cannot reach backend at ${API_BASE_URL}. Start the API on port 8000 and refresh.`);
  }

  if (!response.ok) {
    let message = `Request failed with HTTP ${response.status}`;
    try {
      const errBody = await response.json();
      if (errBody?.error?.message) {
        message = errBody.error.message;
      }
    } catch {
      // Keep HTTP fallback message
    }
    throw new Error(message);
  }

  return (await response.json()) as T;
}

export function getApiBaseUrl(): string {
  return API_BASE_URL;
}

export function fetchHealthStatus(signal?: AbortSignal): Promise<HealthStatus> {
  return requestJson<HealthStatus>('/api/health', { method: 'GET', signal });
}

export function createResearchJob(
  prompt: string,
  maxCompanies = 15,
  dataProvider: 'demo' | 'live' = 'demo'
): Promise<ResearchJobResponse> {
  return requestJson<ResearchJobResponse>('/api/research', {
    method: 'POST',
    body: JSON.stringify({ prompt, max_companies: maxCompanies, data_provider: dataProvider }),
  });
}

export function fetchRecentResearchJobs(page = 1, pageSize = 8): Promise<ResearchJobListResponse> {
  return requestJson<ResearchJobListResponse>(
    `/api/research?page=${page}&page_size=${pageSize}`
  );
}

export function fetchResearchJob(researchId: string): Promise<ResearchJobResponse> {
  return requestJson<ResearchJobResponse>(`/api/research/${encodeURIComponent(researchId)}`);
}

export function fetchResearchResults(
  researchId: string,
  params: {
    page?: number;
    pageSize?: number;
    search?: string;
    country?: string;
    evidenceStatus?: string;
    sortBy?: 'score' | 'name' | 'evidence_count';
    sortOrder?: 'asc' | 'desc';
  }
): Promise<ResearchResultsResponse> {
  const qs = new URLSearchParams();
  qs.set('page', String(params.page ?? 1));
  qs.set('page_size', String(params.pageSize ?? 8));
  if (params.search?.trim()) qs.set('search', params.search.trim());
  if (params.country?.trim()) qs.set('country', params.country.trim());
  if (params.evidenceStatus?.trim()) qs.set('evidence_status', params.evidenceStatus.trim());
  qs.set('sort_by', params.sortBy ?? 'score');
  qs.set('sort_order', params.sortOrder ?? 'desc');
  return requestJson<ResearchResultsResponse>(
    `/api/research/${encodeURIComponent(researchId)}/results?${qs.toString()}`
  );
}

export function fetchEntityEvidence(entityId: string): Promise<EntityEvidenceResponse> {
  return requestJson<EntityEvidenceResponse>(
    `/api/entities/${encodeURIComponent(entityId)}/evidence`
  );
}

export function fetchEntityScore(entityId: string): Promise<EntityScoreResponse> {
  return requestJson<EntityScoreResponse>(`/api/entities/${encodeURIComponent(entityId)}/score`);
}

export function createEnrichmentPreview(
  operationName: string,
  companyIds: string[],
  researchJobId?: string
): Promise<EnrichmentJobResponse> {
  return requestJson<EnrichmentJobResponse>('/api/enrichments', {
    method: 'POST',
    body: JSON.stringify({
      operation_name: operationName,
      company_ids: companyIds,
      research_job_id: researchJobId ?? null,
    }),
  });
}

export function runEnrichmentJob(
  enrichmentId: string,
  retryFailedOnly = false
): Promise<EnrichmentJobResponse> {
  return requestJson<EnrichmentJobResponse>(
    `/api/enrichments/${encodeURIComponent(enrichmentId)}/run`,
    {
      method: 'POST',
      body: JSON.stringify({ confirmed: true, retry_failed_only: retryFailedOnly }),
    }
  );
}

export function fetchEnrichmentJob(enrichmentId: string): Promise<EnrichmentJobResponse> {
  return requestJson<EnrichmentJobResponse>(
    `/api/enrichments/${encodeURIComponent(enrichmentId)}`
  );
}

export function getCsvExportUrl(researchId: string): string {
  return `${API_BASE_URL}/api/export/${encodeURIComponent(researchId)}.csv`;
}
