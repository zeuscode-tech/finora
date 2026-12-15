export type ApiError = { code?: string; message?: string; request_id?: string; blocking_links_meta?:import("./obligations").LinkPage; blocking_links?: {transaction_id:string;obligation_id:string;settlement_id:string}[]; details?: {field:string;code:string}[] };
export class ApiFailure extends Error {
  constructor(public readonly status:number, public readonly detail:ApiError, public readonly retryAfter:string|null=null) {
    super(detail.message || 'The request did not complete.');
  }
}
let csrf: string | null = null;
export async function csrfToken(): Promise<string> {
  const response = await fetch('/api/v1/auth/csrf', { credentials: 'same-origin', cache: 'no-store' });
  if (!response.ok) throw new Error('Cannot initialize secure form');
  const data: {csrfToken: string} = await response.json();
  csrf = data.csrfToken;
  return csrf;
}
export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const method = options.method ?? 'GET';
  const headers = new Headers(options.headers);
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json');
  if (method !== 'GET' && method !== 'HEAD') headers.set('X-CSRFToken', await csrfToken());
  const response = await fetch(`/api/v1${path}`, { ...options, headers, credentials: 'same-origin', cache: 'no-store' });
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 403 && method !== 'GET') csrf = null;
    const error = data as ApiError;
    throw new ApiFailure(response.status,error,response.headers.get('Retry-After'));
  }
  return data as T;
}
export const post = <T>(path: string, body: unknown) => api<T>(path, {method:'POST',body:JSON.stringify(body)});
export const patch = <T>(path: string, body: unknown) => api<T>(path, {method:'PATCH',body:JSON.stringify(body)});
export const del = <T>(path: string) => api<T>(path, {method:'DELETE'});
export type Organization = {id:string;name:string;base_currency:string;timezone:string;reporting_start:string;authorization_revision:number};
export type Member = {id:string;email:string;role:'owner'|'editor'|'viewer';state:'active'|'revoked'};
