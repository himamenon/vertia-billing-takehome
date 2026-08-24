import { useEffect, useState } from "react";
import { getOpsToken, setOpsToken, getCustomers, getCustomerDetail, issueCredit, overrideLineItem } from "../api";

interface Customer {
  id: number;
  name: string;
  email: string;
  is_active: boolean;
}
interface LineItem {
  id: number;
  tier_label: string;
  units: number;
  amount_cents: number;
  original_amount_cents: number | null;
  override_reason: string | null;
}
interface Invoice {
  id: number;
  period_start: string;
  status: string;
  total_amount_cents: number;
  line_items: LineItem[];
}
interface CustomerDetail extends Customer {
  invoices: Invoice[];
  anomaly: { is_anomalous: boolean; last_24h_units: number; baseline_daily_avg_units: number };
}

function formatCents(cents: number) {
  return `$${(cents / 100).toFixed(2)}`;
}

function generateIdempotencyKey() {
  return typeof crypto.randomUUID === "function" ? crypto.randomUUID() : `key-${Date.now()}-${Math.random()}`;
}

export default function OpsConsole() {
  const [token, setTokenState] = useState(getOpsToken());
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [selected, setSelected] = useState<CustomerDetail | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  // Credit form state
  const [creditAmount, setCreditAmount] = useState("");
  const [creditReason, setCreditReason] = useState("");
  const [creditKey, setCreditKey] = useState(generateIdempotencyKey());
  const [issuingCredit, setIssuingCredit] = useState(false);

  // Override form state
  const [overrideTarget, setOverrideTarget] = useState<{ invoiceId: number; lineItemId: number } | null>(null);
  const [overrideAmount, setOverrideAmount] = useState("");
  const [overrideReason, setOverrideReason] = useState("");
  const [overriding, setOverriding] = useState(false);

  const loadCustomers = async () => {
    if (!token) return;
    setError("");
    try {
      const res = await getCustomers();
      setCustomers(res.results || []);
    } catch (e: any) {
      setError(e.message);
    }
  };

  useEffect(() => {
    loadCustomers();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleSaveToken = () => {
    setOpsToken(token);
    loadCustomers();
  };

  const openCustomer = async (id: number) => {
    setError("");
    setMessage("");
    try {
      const detail = await getCustomerDetail(id);
      setSelected(detail);
      setCreditKey(generateIdempotencyKey()); // fresh key per customer view
    } catch (e: any) {
      setError(e.message);
    }
  };

  const handleIssueCredit = async () => {
    if (!selected) return;
    const amountCents = Math.round(parseFloat(creditAmount) * 100);
    if (!amountCents || amountCents <= 0 || !creditReason.trim()) {
      setError("Enter a positive amount and a reason before issuing a credit.");
      return;
    }
    if (!window.confirm(`Issue a ${formatCents(amountCents)} credit to ${selected.name}? This cannot be undone.`)) {
      return;
    }
    setIssuingCredit(true);
    setError("");
    try {
      await issueCredit(selected.id, { amount_cents: amountCents, reason: creditReason, idempotency_key: creditKey });
      setMessage("Credit issued.");
      setCreditAmount("");
      setCreditReason("");
      setCreditKey(generateIdempotencyKey()); // rotate for the NEXT distinct action
      await openCustomer(selected.id);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setIssuingCredit(false);
    }
  };

  const handleOverride = async () => {
    if (!overrideTarget) return;
    const amountCents = Math.round(parseFloat(overrideAmount) * 100);
    if (isNaN(amountCents) || amountCents < 0 || !overrideReason.trim()) {
      setError("Enter a valid amount and a reason before overriding a line item.");
      return;
    }
    if (!window.confirm(`Override this line item to ${formatCents(amountCents)}? This is audited and visible to the customer.`)) {
      return;
    }
    setOverriding(true);
    setError("");
    try {
      await overrideLineItem(overrideTarget.invoiceId, overrideTarget.lineItemId, {
        amount_cents: amountCents,
        reason: overrideReason,
      });
      setMessage("Line item overridden.");
      setOverrideTarget(null);
      setOverrideAmount("");
      setOverrideReason("");
      if (selected) await openCustomer(selected.id);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setOverriding(false);
    }
  };

  return (
    <div className="container">
      <h1>Ops Console</h1>

      <div className="card">
        <label>Ops Auth Token</label>
        <input type="text" placeholder="DRF token" value={token} onChange={(e) => setTokenState(e.target.value)} />
        <div>
          <button onClick={handleSaveToken}>Load Customers</button>
        </div>
        {error && <div className="error">{error}</div>}
        {message && <div className="success">{message}</div>}
      </div>

      {!selected && (
        <div className="card">
          <h2>Customers</h2>
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Email</th>
                <th>Active</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {customers.map((c) => (
                <tr key={c.id}>
                  <td>{c.name}</td>
                  <td>{c.email}</td>
                  <td>{c.is_active ? "Yes" : "No"}</td>
                  <td>
                    <button onClick={() => openCustomer(c.id)}>View</button>
                  </td>
                </tr>
              ))}
              {customers.length === 0 && (
                <tr>
                  <td colSpan={4}>No customers loaded.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {selected && (
        <>
          <button onClick={() => setSelected(null)}>&larr; Back to customer list</button>
          <div className="card">
            <h2>
              {selected.name}{" "}
              {selected.anomaly.is_anomalous && <span className="badge anomaly">⚠ usage anomaly</span>}
            </h2>
            <p>{selected.email}</p>
            <p style={{ fontSize: 13, color: "#555" }}>
              Last 24h: {selected.anomaly.last_24h_units.toLocaleString()} units — 30-day daily avg:{" "}
              {selected.anomaly.baseline_daily_avg_units.toLocaleString()} units
            </p>
          </div>

          <div className="card">
            <h2>Issue Credit</h2>
            <label>Amount (USD)</label>
            <input type="number" step="0.01" value={creditAmount} onChange={(e) => setCreditAmount(e.target.value)} />
            <label>Reason</label>
            <textarea value={creditReason} onChange={(e) => setCreditReason(e.target.value)} rows={2} />
            <div>
              <button onClick={handleIssueCredit} disabled={issuingCredit}>
                {issuingCredit ? "Issuing…" : "Issue Credit"}
              </button>
            </div>
          </div>

          <h2>Invoices</h2>
          {selected.invoices.map((inv) => (
            <div className="card" key={inv.id}>
              <strong>
                Invoice #{inv.id} — <span className={`badge ${inv.status}`}>{inv.status}</span> —{" "}
                {formatCents(inv.total_amount_cents)}
              </strong>
              <table>
                <thead>
                  <tr>
                    <th>Tier</th>
                    <th>Units</th>
                    <th>Amount</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {inv.line_items.map((li) => (
                    <tr key={li.id}>
                      <td>
                        {li.tier_label}
                        {li.override_reason && (
                          <div style={{ fontSize: 12, color: "#b00020" }}>
                            Overridden (was {formatCents(li.original_amount_cents ?? 0)}): {li.override_reason}
                          </div>
                        )}
                      </td>
                      <td>{li.units.toLocaleString()}</td>
                      <td>{formatCents(li.amount_cents)}</td>
                      <td>
                        <button
                          onClick={() => {
                            setOverrideTarget({ invoiceId: inv.id, lineItemId: li.id });
                            setOverrideAmount((li.amount_cents / 100).toString());
                          }}
                        >
                          Override
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}

          {overrideTarget && (
            <div className="card">
              <h2>
                Override Line Item #{overrideTarget.lineItemId}
              </h2>
              <label>New Amount (USD)</label>
              <input type="number" step="0.01" value={overrideAmount} onChange={(e) => setOverrideAmount(e.target.value)} />
              <label>Reason (required, audited)</label>
              <textarea value={overrideReason} onChange={(e) => setOverrideReason(e.target.value)} rows={2} />
              <div>
                <button onClick={handleOverride} disabled={overriding}>
                  {overriding ? "Saving…" : "Confirm Override"}
                </button>{" "}
                <button onClick={() => setOverrideTarget(null)} style={{ background: "#888" }}>
                  Cancel
                </button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
