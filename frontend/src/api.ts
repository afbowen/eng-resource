export type Diagnostic = { code: string; message: string };
export type Capability = { name: string; intents: string[]; modes: string[]; share_limit: number };
export type Resource = {
  resource_id: string; name: string; kind: string; steward: string;
  capabilities: Capability[]; administrative_state: string; presence: string;
  operational_state: string; observed_at: string | null; observation_source: string;
  availability: string; binding_generation: number; holds: string[]; enforcement: string;
};
export type Job = {
  job_id: string; lease_id: string | null; state: string; project: string | null;
  principal_id: string | null; updated_at: string; outcome: string | null;
};
export type JobDetails = {
  state: string; source_sha256: string; lease_id: string;
  result: { outcome: string; exit_status: number | null; elapsed_ms: number } | null;
};
export type AuditEvent = {
  event_id: string; time: string; action: string; outcome: string; reason: string;
  principal_id: string | null; project: string | null; details: Record<string, unknown>;
};
export type Host = {
  label: string; transport: 'unix' | 'ssh'; connectivity: 'online' | 'offline' | 'unknown';
  host: { host_id: string; name: string; mode: string; project: string | null } | null;
  checked_at: string | null; last_seen: string | null;
  connection_error: Diagnostic | null; resource_error: Diagnostic | null;
  resources: Resource[]; jobs: Job[]; events: AuditEvent[];
  audit_error: Diagnostic | null; audit_syncing: boolean;
};
export type Snapshot = { hosts: Host[] };

const access = location.protocol === 'http:' ? new URLSearchParams(location.hash.slice(1)).get('access') : null;
if (access) {
  sessionStorage.setItem('erm-web-access', access);
  history.replaceState(null, '', location.pathname);
}

export class ApiError extends Error {
  constructor(public code: string, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, signal: AbortSignal): Promise<T> {
  const token = location.protocol === 'http:' ? sessionStorage.getItem('erm-web-access') : null;
  const response = await fetch(`/api/${path}`, {
    signal, headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!response.ok) {
    const failure: { code?: string; message: string } = await response.json();
    throw new ApiError(failure.code ?? String(response.status), failure.message);
  }
  return response.json() as Promise<T>;
}
