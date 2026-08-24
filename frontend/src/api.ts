const API_BASE = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

export function getCustomerApiKey(): string {
  return localStorage.getItem("vertia_customer_api_key") || "";
}
export function setCustomerApiKey(key: string) {
  localStorage.setItem("vertia_customer_api_key", key);
}

export function getOpsToken(): string {
  return localStorage.getItem("vertia_ops_token") || "";
}
export function setOpsToken(token: string) {
  localStorage.setItem("vertia_ops_token", token);
}

async function request(path: string, options: RequestInit = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = body.detail || JSON.stringify(body);
    } catch {
      /* no JSON body */
    }
    throw new Error(`${response.status}: ${detail}`);
  }
  if (response.status === 204) return null;
  return response.json();
}

// --- Customer-facing ---

export function customerFetch(path: string, options: RequestInit = {}) {
  const key = getCustomerApiKey();
  return request(path, {
    ...options,
    headers: { ...(options.headers || {}), Authorization: `Bearer ${key}` },
  });
}

export const getUsage = (params: { start?: string; end?: string; api_key?: string } = {}) => {
  const qs = new URLSearchParams(params as Record<string, string>).toString();
  return customerFetch(`/v1/usage/${qs ? `?${qs}` : ""}`);
};

export const getInvoices = () => customerFetch("/v1/invoices/");
export const getInvoiceDetail = (id: number) => customerFetch(`/v1/invoices/${id}/`);

// --- Ops-facing ---

export function opsFetch(path: string, options: RequestInit = {}) {
  const token = getOpsToken();
  return request(path, {
    ...options,
    headers: { ...(options.headers || {}), Authorization: `Token ${token}` },
  });
}

export const getCustomers = () => opsFetch("/ops/customers/");
export const getCustomerDetail = (id: number) => opsFetch(`/ops/customers/${id}/`);

export const issueCredit = (
  customerId: number,
  payload: { amount_cents: number; reason: string; idempotency_key: string; invoice_id?: number }
) =>
  opsFetch(`/ops/customers/${customerId}/credits`, {
    method: "POST",
    body: JSON.stringify(payload),
  });

export const overrideLineItem = (
  invoiceId: number,
  lineItemId: number,
  payload: { amount_cents: number; reason: string }
) =>
  opsFetch(`/ops/invoices/${invoiceId}/line-items/${lineItemId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
