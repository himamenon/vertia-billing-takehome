import { useEffect, useState } from "react";
import { getCustomerApiKey, setCustomerApiKey, getUsage, getInvoices, getInvoiceDetail } from "../api";

interface UsageEvent {
  id: number;
  endpoint: string;
  units: number;
  occurred_at: string;
}
interface Invoice {
  id: number;
  period_start: string;
  period_end: string;
  status: string;
  total_amount_cents: number;
}
interface LineItem {
  id: number;
  tier_label: string;
  units: number;
  amount_cents: number;
  override_reason: string | null;
}
interface InvoiceDetail extends Invoice {
  line_items: LineItem[];
}

function formatCents(cents: number) {
  return `$${(cents / 100).toFixed(2)}`;
}

export default function CustomerDashboard() {
  const [apiKey, setApiKeyState] = useState(getCustomerApiKey());
  const [usage, setUsage] = useState<UsageEvent[]>([]);
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [selectedInvoice, setSelectedInvoice] = useState<InvoiceDetail | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const loadData = async () => {
    if (!apiKey) return;
    setLoading(true);
    setError("");
    try {
      const [usageRes, invoicesRes] = await Promise.all([getUsage(), getInvoices()]);
      setUsage(usageRes.results || []);
      setInvoices(invoicesRes.results || []);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleSaveKey = () => {
    setCustomerApiKey(apiKey);
    loadData();
  };

  const openInvoice = async (id: number) => {
    setError("");
    try {
      const detail = await getInvoiceDetail(id);
      setSelectedInvoice(detail);
    } catch (e: any) {
      setError(e.message);
    }
  };

  // Group usage by endpoint for a simple bar chart — no charting library needed
  // for this level of detail, and it avoids an extra dependency for one chart.
  const byEndpoint: Record<string, number> = {};
  usage.forEach((e) => {
    byEndpoint[e.endpoint] = (byEndpoint[e.endpoint] || 0) + e.units;
  });
  const maxUnits = Math.max(1, ...Object.values(byEndpoint));

  return (
    <div className="container">
      <h1>Customer Dashboard</h1>

      <div className="card">
        <label>API Key</label>
        <input
          type="text"
          placeholder="vk_live_..."
          value={apiKey}
          onChange={(e) => setApiKeyState(e.target.value)}
        />
        <div>
          <button onClick={handleSaveKey}>Load Account</button>
        </div>
        {error && <div className="error">{error}</div>}
        {loading && <div>Loading…</div>}
      </div>

      {!selectedInvoice && (
        <>
          <h2>Current Period Usage (by endpoint)</h2>
          <div className="card">
            {Object.keys(byEndpoint).length === 0 && <div>No usage in the returned window.</div>}
            {Object.entries(byEndpoint).map(([endpoint, units]) => (
              <div className="bar-row" key={endpoint}>
                <div style={{ width: 220, fontSize: 13 }}>{endpoint}</div>
                <div className="bar-track">
                  <div className="bar-fill" style={{ width: `${(units / maxUnits) * 100}%` }} />
                </div>
                <div style={{ width: 80, textAlign: "right", fontSize: 13 }}>{units.toLocaleString()}</div>
              </div>
            ))}
          </div>

          <h2>Invoices</h2>
          <div className="card">
            <table>
              <thead>
                <tr>
                  <th>Period</th>
                  <th>Status</th>
                  <th>Total</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {invoices.map((inv) => (
                  <tr key={inv.id}>
                    <td>
                      {new Date(inv.period_start).toLocaleDateString()} –{" "}
                      {new Date(inv.period_end).toLocaleDateString()}
                    </td>
                    <td>
                      <span className={`badge ${inv.status}`}>{inv.status}</span>
                    </td>
                    <td>{formatCents(inv.total_amount_cents)}</td>
                    <td>
                      <button onClick={() => openInvoice(inv.id)}>View</button>
                    </td>
                  </tr>
                ))}
                {invoices.length === 0 && (
                  <tr>
                    <td colSpan={4}>No invoices yet.</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </>
      )}

      {selectedInvoice && (
        <div className="card">
          <button onClick={() => setSelectedInvoice(null)}>&larr; Back to invoices</button>
          <h2>
            Invoice #{selectedInvoice.id} — <span className={`badge ${selectedInvoice.status}`}>{selectedInvoice.status}</span>
          </h2>
          <table>
            <thead>
              <tr>
                <th>Tier</th>
                <th>Units</th>
                <th>Amount</th>
              </tr>
            </thead>
            <tbody>
              {selectedInvoice.line_items.map((li) => (
                <tr key={li.id}>
                  <td>
                    {li.tier_label}
                    {li.override_reason && <div style={{ fontSize: 12, color: "#b00020" }}>Overridden: {li.override_reason}</div>}
                  </td>
                  <td>{li.units.toLocaleString()}</td>
                  <td>{formatCents(li.amount_cents)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>
            <strong>Total: {formatCents(selectedInvoice.total_amount_cents)}</strong>
          </p>
        </div>
      )}
    </div>
  );
}
