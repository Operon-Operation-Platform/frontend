"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Copy, KeyRound } from "lucide-react";
import { operonApi } from "../../api/operon";
import { API_BASE_URL } from "../../config";

export default function AgentIntegratePanel({ agent, details }) {
  const [keys, setKeys] = useState([]);
  const [usage, setUsage] = useState(null);
  const [keyName, setKeyName] = useState("Production key");
  const [newSecret, setNewSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("Hi, I need help with my account.");
  const [customerData, setCustomerData] = useState('{"plan":"Pro"}');
  const [preview, setPreview] = useState(null);
  const [previewError, setPreviewError] = useState("");
  const [previewBusy, setPreviewBusy] = useState(false);

  const refresh = useCallback(async () => {
    if (!agent?.id) return;
    const [keyResult, usageResult] = await Promise.allSettled([
      operonApi.agents.getAgentApiKeys(agent.id),
      operonApi.agents.getAgentApiUsage(agent.id),
    ]);
    if (keyResult.status === "fulfilled") setKeys(keyResult.value || []);
    if (usageResult.status === "fulfilled") setUsage(usageResult.value);
  }, [agent?.id]);

  useEffect(() => { refresh(); }, [refresh]);

  const copy = async (value) => {
    try { await navigator.clipboard.writeText(value); } catch {}
  };

  const generateKey = async () => {
    setBusy(true);
    setError("");
    try {
      const result = await operonApi.agents.createAgentApiKey(agent.id, { name: keyName });
      setNewSecret(result.api_key);
      await refresh();
    } catch (err) {
      setError(err.message || "Could not create the API key.");
    } finally { setBusy(false); }
  };

  const revokeKey = async (keyId) => {
    if (!window.confirm("Revoke this agent API key? Calls using it will stop working.")) return;
    setBusy(true);
    setError("");
    try {
      await operonApi.agents.revokeAgentApiKey(agent.id, keyId);
      await refresh();
    } catch (err) {
      setError(err.message || "Could not revoke this API key.");
    } finally { setBusy(false); }
  };

  const runPreview = async (event) => {
    event.preventDefault();
    setPreviewBusy(true);
    setPreviewError("");
    setPreview(null);
    try {
      setPreview(await operonApi.agents.previewAgent(agent.id, {
        message,
        customer_data: JSON.parse(customerData || "{}"),
      }));
    } catch (err) {
      setPreviewError(err.message || "Could not preview this agent.");
    } finally { setPreviewBusy(false); }
  };

  const curlSnippet = `curl -X POST "${API_BASE_URL}/v1/run" \\
  -H "Authorization: Bearer $OPERON_AGENT_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"message":"Where is my order?","conversation_id":"customer-123","customer_data":{"plan":"Pro"}}'`;
  const jsSnippet = `const response = await fetch("${API_BASE_URL}/v1/run", {
  method: "POST",
  headers: {
    Authorization: "Bearer " + process.env.OPERON_AGENT_API_KEY,
    "Content-Type": "application/json"
  },
  body: JSON.stringify({
    message,
    conversation_id,
    customer_data: { plan: "Pro" }
  })
});
const result = await response.json();
// result.text, result.actions, result.conversation_id`;
  const actions = (details?.allowed_actions || []).filter((item) => item !== "*");

  return (
    <div className="space-y-5">
      <section className="bg-white dark:bg-slate-900 p-6 rounded-2xl border border-slate-200 dark:border-slate-800 space-y-4">
        <div>
          <h3 className="text-sm font-bold text-slate-900 dark:text-slate-100">Start this agent from your application</h3>
          <p className="text-xs text-slate-500 mt-1">The key identifies this agent. Keep it in your server environment; never expose it in browser code.</p>
        </div>
        <div className="flex flex-col sm:flex-row gap-2">
          <input value={keyName} onChange={(e) => setKeyName(e.target.value)} maxLength={100} className="flex-1 px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-950 text-xs" aria-label="API key name" />
          <button onClick={generateKey} disabled={busy} className="px-4 py-2 rounded-lg bg-blue-600 text-white text-xs font-semibold disabled:opacity-50"><KeyRound className="inline w-3.5 h-3.5 mr-1.5" />{busy ? "Working…" : "Generate API key"}</button>
        </div>
        {error && <p className="text-xs text-rose-600">{error}</p>}
        {newSecret && <div className="p-4 rounded-xl border border-amber-300 bg-amber-50 space-y-2"><p className="text-xs font-bold text-amber-900">Copy this secret now. It will only be shown once.</p><div className="flex gap-2"><code className="flex-1 min-w-0 break-all text-xs text-slate-800">{newSecret}</code><button onClick={() => copy(newSecret)} className="shrink-0 px-3 py-1.5 rounded-lg bg-white border border-amber-300 text-xs font-semibold"><Copy className="inline w-3 h-3 mr-1" />Copy</button></div><button onClick={() => setNewSecret("")} className="text-[11px] text-amber-900 underline">Hide key</button></div>}
        <div className="space-y-2"><h4 className="text-xs font-bold text-slate-800 dark:text-slate-200">Agent API keys</h4>{keys.length ? keys.map((key) => <div key={key.id} className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 dark:border-slate-800 p-3 text-xs"><div className="min-w-0"><div className="font-semibold text-slate-800 dark:text-slate-200">{key.name} <code className="ml-2 text-slate-500">{key.key_prefix}…</code></div><div className="text-[11px] text-slate-500">{key.revoked_at ? "Revoked" : key.last_used_at ? `Last used ${new Date(key.last_used_at).toLocaleString()}` : "Never used"}</div></div>{!key.revoked_at && <button onClick={() => revokeKey(key.id)} disabled={busy} className="shrink-0 text-rose-600 font-semibold">Revoke</button>}</div>) : <p className="text-xs text-slate-500">No agent API keys yet.</p>}</div>
      </section>

      <section className="bg-white dark:bg-slate-900 p-6 rounded-2xl border border-slate-200 dark:border-slate-800 space-y-4">
        <div><h3 className="text-sm font-bold text-slate-900 dark:text-slate-100">Call the single run endpoint</h3><p className="text-xs text-slate-500 mt-1">Send the latest message and optional customer data. Operon keeps conversation history by conversation ID.</p></div>
        <div><div className="flex items-center justify-between mb-1"><span className="text-xs font-semibold">cURL</span><button onClick={() => copy(curlSnippet)} className="text-[11px] text-blue-600"><Copy className="inline w-3 h-3 mr-1" />Copy</button></div><pre className="overflow-x-auto whitespace-pre-wrap break-all rounded-xl bg-slate-950 p-4 text-[11px] text-emerald-300">{curlSnippet}</pre></div>
        <div><div className="flex items-center justify-between mb-1"><span className="text-xs font-semibold">JavaScript (server-side)</span><button onClick={() => copy(jsSnippet)} className="text-[11px] text-blue-600"><Copy className="inline w-3 h-3 mr-1" />Copy</button></div><pre className="overflow-x-auto whitespace-pre-wrap break-all rounded-xl bg-slate-950 p-4 text-[11px] text-blue-200">{jsSnippet}</pre></div>
        <div><span className="text-xs font-semibold">Response shape</span><pre className="overflow-x-auto whitespace-pre-wrap rounded-xl bg-slate-950 p-4 text-[11px] text-amber-200 mt-1">{`{
  "agent_id": "...",
  "run_id": "...",
  "conversation_id": "...",
  "text": "...",
  "actions": [{ "type": "request_refund", "payload": {}, "approval_required": true }],
  "usage": { "total_tokens": 0, "latency_ms": 0 }
}`}</pre><p className="text-[11px] text-slate-500 mt-1">Reuse the returned conversation_id on the next turn. Suggested actions are returned for your application to handle; they are not run automatically.</p></div>
      </section>

      <section className="bg-white dark:bg-slate-900 p-6 rounded-2xl border border-slate-200 dark:border-slate-800 space-y-4">
        <div><h3 className="text-sm font-bold text-slate-900 dark:text-slate-100">Live API tester</h3><p className="text-xs text-slate-500 mt-1">Preview the active agent version with sample customer data. This uses your signed-in session, not an API key.</p></div>
        <form onSubmit={runPreview} className="grid grid-cols-1 lg:grid-cols-2 gap-3"><textarea value={message} onChange={(e) => setMessage(e.target.value)} rows={4} maxLength={20000} className="w-full rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-950 p-3 text-xs" aria-label="Test message" /><textarea value={customerData} onChange={(e) => setCustomerData(e.target.value)} rows={4} className="w-full rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-950 p-3 font-mono text-xs" aria-label="Sample customer data JSON" /><button type="submit" disabled={previewBusy || !message.trim()} className="lg:col-span-2 justify-self-start px-4 py-2 rounded-lg bg-blue-600 text-white text-xs font-semibold disabled:opacity-50">{previewBusy ? "Running preview…" : "Test agent"}</button></form>
        {previewError && <p className="text-xs text-rose-600">{previewError}</p>}
        {preview && <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 space-y-3"><div><span className="text-[10px] uppercase font-bold text-slate-500">Response</span><p className="text-xs text-slate-800 dark:text-slate-200 whitespace-pre-wrap mt-1">{preview.text}</p></div><div><span className="text-[10px] uppercase font-bold text-slate-500">Recommended actions</span><pre className="overflow-x-auto whitespace-pre-wrap break-all text-[11px] bg-slate-50 dark:bg-slate-950 rounded-lg p-3 mt-1">{JSON.stringify(preview.actions || [], null, 2)}</pre></div></div>}
      </section>

      <section className="bg-white dark:bg-slate-900 p-6 rounded-2xl border border-slate-200 dark:border-slate-800 space-y-3">
        <h3 className="text-sm font-bold text-slate-900 dark:text-slate-100">Recommended actions</h3><p className="text-xs text-slate-500">Your application receives these suggested action objects and decides how to handle them. Operon does not execute them through this endpoint.</p>
        <div className="flex flex-wrap gap-2">{actions.map((action) => <span key={action} className="px-2.5 py-1 rounded-lg bg-indigo-50 text-indigo-700 border border-indigo-100 text-[11px] font-mono">{action}</span>)}{!actions.length && <span className="text-xs text-slate-500">No specific action slugs are enabled for this agent.</span>}</div>
      </section>

      <section className="bg-white dark:bg-slate-900 p-6 rounded-2xl border border-slate-200 dark:border-slate-800 space-y-3">
        <div className="flex items-center justify-between"><h3 className="text-sm font-bold text-slate-900 dark:text-slate-100">API usage · last 30 days</h3><button onClick={refresh} className="text-[11px] text-blue-600">Refresh</button></div>
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3 text-xs">{[["Requests", usage?.requests], ["Successful", usage?.successful_requests], ["Failed", usage?.failed_requests], ["Tokens", usage?.total_tokens], ["Avg latency", `${usage?.average_latency_ms || 0} ms`]].map(([label, value]) => <div key={label} className="rounded-xl bg-slate-50 dark:bg-slate-800 p-3"><span className="text-slate-500">{label}</span><strong className="block text-lg">{value || 0}</strong></div>)}</div>
        {(usage?.by_key || []).map((key) => <div key={key.key_id} className="flex justify-between gap-3 border-t border-slate-100 dark:border-slate-800 pt-2 text-[11px]"><span className="font-semibold">{key.name} · {key.key_prefix}…{key.revoked ? " (revoked)" : ""}</span><span>{key.requests} requests · {key.total_tokens} tokens · {key.average_latency_ms} ms avg</span></div>)}
      </section>

      <section className="rounded-2xl border border-dashed border-slate-300 p-5 text-xs text-slate-500 dark:border-slate-700">Webhook notifications for important agent events are planned as a follow-up. For now, your application receives each response directly from <code>/v1/run</code>.</section>
    </div>
  );
}
