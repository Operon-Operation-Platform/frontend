"use client";

import React, { useState, useEffect, useCallback, useRef } from "react";
import {
  ArrowLeft,
  Bot,
  Play,
  Pause,
  Trash2,
  Save,
  CheckCircle2,
  XCircle,
  AlertCircle,
  Layers,
  Database,
  Wrench,
  Activity,
  Sliders,
  Sparkles,
  Shield,
  Clock,
  RotateCw,
  FileCheck,
  Check,
  AlertTriangle,
  ExternalLink,
  Code2,
  Paperclip,
  X,
} from "lucide-react";
import { operonApi } from "../../api/operon";
import AgentIntegratePanel from "./AgentIntegratePanel";

const readFileAsDataUrl = (file) => new Promise((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(reader.result);
  reader.onerror = () => reject(new Error(`Could not read ${file.name}.`));
  reader.readAsDataURL(file);
});

const getVideoFrames = (file) => new Promise((resolve, reject) => {
  const video = document.createElement("video");
  const objectUrl = URL.createObjectURL(file);
  video.preload = "metadata";
  video.muted = true;
  video.onloadedmetadata = async () => {
    try {
      const duration = video.duration || 0;
      const times = [...new Set([Math.min(0.05, duration / 2), duration / 2, Math.max(0.05, duration - 0.1)])];
      const frames = [];
      for (const time of times) {
        video.currentTime = time;
        await new Promise((done, fail) => {
          video.onseeked = done;
          video.onerror = fail;
        });
        const scale = Math.min(1, 1280 / Math.max(video.videoWidth, video.videoHeight));
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
        canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
        canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
        frames.push(canvas.toDataURL("image/jpeg", 0.78));
      }
      resolve(frames);
    } catch {
      reject(new Error(`Could not read video frames from ${file.name}.`));
    } finally {
      URL.revokeObjectURL(objectUrl);
    }
  };
  video.onerror = () => {
    URL.revokeObjectURL(objectUrl);
    reject(new Error(`Could not open ${file.name}.`));
  };
  video.src = objectUrl;
});

export default function AgentDetailView({
  agent,
  onTriggerRun,
  onOpenRun,
  onBack,
  onRefresh,
  initialTab = "overview",
}) {
  const [details, setDetails] = useState(null);
  const [loading, setLoading] = useState(true);
  const [activeTab, setActiveTab] = useState(initialTab); // overview | runs | evaluations | integrate | integrations | tools | settings
  const [actionLoading, setActionLoading] = useState(false);
  const [feedbackMsg, setFeedbackMsg] = useState({ text: "", type: "" });
  const [testMessage, setTestMessage] = useState("");
  const [testingAgent, setTestingAgent] = useState(false);
  const [testError, setTestError] = useState("");
  const [latestTestRun, setLatestTestRun] = useState(null);
  const [testMedia, setTestMedia] = useState([]);
  const mediaInputRef = useRef(null);

  // ── Evaluations Tab State ─────────────────────────────────────────────
  const [evalSummary, setEvalSummary] = useState(null);
  const [evalScenarios, setEvalScenarios] = useState([]);
  const [runningEval, setRunningEval] = useState(false);
  const [selectedScenarioId, setSelectedScenarioId] = useState("");

  // ── Settings & Edit Form ──────────────────────────────────────────────
  const [editForm, setEditForm] = useState({
    name: "",
    description: "",
    instructions: "",
    model: "openai/gpt-oss-120b",
  });
  const [savingConfig, setSavingConfig] = useState(false);
  const [availableTools, setAvailableTools] = useState([]);
  const [selectedToolSlugs, setSelectedToolSlugs] = useState([]);
  const [savingTools, setSavingTools] = useState(false);
  const [mcpServers, setMcpServers] = useState([]);
  const [mcpConnectForm, setMcpConnectForm] = useState({ name: "", server_url: "", transport_type: "stream", auth_token: "" });
  const [connectingMcp, setConnectingMcp] = useState(false);
  const [mcpConnectError, setMcpConnectError] = useState("");
  const [workspaceIntegrations, setWorkspaceIntegrations] = useState([]);
  const [selectedIntegrationKeys, setSelectedIntegrationKeys] = useState([]);
  const [savingIntegrations, setSavingIntegrations] = useState(false);
  const [integrationCatalog, setIntegrationCatalog] = useState([]);
  const [connectingProvider, setConnectingProvider] = useState(null);
  const [integrationCredentials, setIntegrationCredentials] = useState({});
  const [integrationError, setIntegrationError] = useState("");
  const [dataSourceOptions, setDataSourceOptions] = useState([]);
  const [knowledgeOptions, setKnowledgeOptions] = useState([]);
  const [selectedDataSourceIds, setSelectedDataSourceIds] = useState([]);
  const [selectedKnowledgeIds, setSelectedKnowledgeIds] = useState([]);
  const [savingDataAccess, setSavingDataAccess] = useState(false);
  const [customToolForm, setCustomToolForm] = useState({ name: "", description: "", endpoint_url: "", method: "POST", parameters: '{\n  "type": "object",\n  "properties": {},\n  "required": []\n}', auth_header: "Authorization", auth_token: "" });
  const [savingCustomTool, setSavingCustomTool] = useState(false);
  const [customToolError, setCustomToolError] = useState("");

  // ── Deliberate Double-Confirmation Deletion State (Section 16) ─────────
  const [showDeleteModal, setShowDeleteModal] = useState(false);
  const [deleteStep, setDeleteStep] = useState(1); // 1: Warning dialog | 2: Type exact name & checkbox
  const [typedNameConfirm, setTypedNameConfirm] = useState("");
  const [acknowledgedPermanent, setAcknowledgedPermanent] = useState(false);
  const [deleting, setDeleting] = useState(false);

  // ── Pre-publish Readiness Check (Section 13) ──────────────────────────
  const [readiness, setReadiness] = useState(null);

  const fetchDetails = useCallback(async () => {
    if (!agent?.id) return;
    setLoading(true);
    try {
      const [agentData, evalData, scenariosData, readinessData, toolsData, mcpData, integrationsData, catalogData, dataSourceData, knowledgeData, customToolsData] = await Promise.allSettled([
        operonApi.agents.getAgentDetails(agent.id),
        operonApi.evaluations.getSummary(agent.id),
        operonApi.evaluations.getScenarios(agent.id),
        operonApi.agents.getReadiness(agent.id),
        operonApi.toolsAndMcp.getTools(),
        operonApi.toolsAndMcp.getMcpServers(),
        operonApi.integrations.getConnections(),
        operonApi.integrations.getCatalog(),
        operonApi.dataSources.getDataSources(),
        operonApi.dataSources.getKnowledgeIndexes(),
        operonApi.toolsAndMcp.getCustomTools(agent.id),
      ]);

      if (integrationsData.status === "fulfilled") {
        setWorkspaceIntegrations((integrationsData.value || []).filter((item) => item.status === "connected"));
      }
      if (catalogData.status === "fulfilled") setIntegrationCatalog(catalogData.value || []);
      if (dataSourceData.status === "fulfilled") setDataSourceOptions(dataSourceData.value || []);
      if (knowledgeData.status === "fulfilled") setKnowledgeOptions(knowledgeData.value || []);
      if (mcpData.status === "fulfilled") setMcpServers(mcpData.value || []);

      const builtinTools = toolsData.status === "fulfilled"
        ? (toolsData.value || []).filter((tool) => tool.available)
        : [];
      const approvedMcpTools = mcpData.status === "fulfilled"
        ? (mcpData.value || []).flatMap((server) =>
            (server.discovered_tools || [])
              .filter((tool) => tool.approved)
              .map((tool) => ({
                slug: `mcp_${server.id}_${tool.name}`,
                name: `${server.name}: ${tool.name}`,
                description: tool.description || `Approved tool from ${server.name}.`,
                category: "mcp",
              })),
          )
        : [];
      const customTools = customToolsData.status === "fulfilled" ? (customToolsData.value || []).map((tool) => ({ ...tool, category: "custom", available: true })) : [];
      const toolOptions = [...builtinTools, ...approvedMcpTools, ...customTools];
      setAvailableTools(toolOptions);

      if (agentData.status === "fulfilled") {
        const data = agentData.value;
        setDetails(data);
        const allowedActions = data.allowed_actions || [];
        setSelectedToolSlugs(
          allowedActions.includes("*") ? toolOptions.map((tool) => tool.slug) : allowedActions,
        );
        setEditForm({
          name: data.name || "",
          description: data.description || "",
          instructions: data.instructions || "",
          model: data.model_config_settings?.model || "openai/gpt-oss-120b",
        });
        setSelectedIntegrationKeys(data.model_config_settings?.integration_keys || []);
        setSelectedDataSourceIds(data.model_config_settings?.data_source_ids || []);
        setSelectedKnowledgeIds(data.model_config_settings?.knowledge_index_ids || []);
      }

      if (evalData.status === "fulfilled") {
        setEvalSummary(evalData.value);
      }
      if (scenariosData.status === "fulfilled") {
        setEvalScenarios(scenariosData.value || []);
      }
      if (readinessData.status === "fulfilled") {
        setReadiness(readinessData.value);
      }
    } catch (err) {
      setFeedbackMsg({ text: err.message || "Failed to load agent details.", type: "error" });
    } finally {
      setLoading(false);
    }
  }, [agent?.id]);

  useEffect(() => {
    fetchDetails();
  }, [fetchDetails]);

  useEffect(() => {
    const runId = latestTestRun?.run_id || latestTestRun?.id;
    if (!runId || !["running", "pending"].includes(latestTestRun.status)) return undefined;
    let active = true;
    const pollRun = async () => {
      try {
        const latest = await operonApi.runs.getRunDetails(runId);
        if (active) setLatestTestRun({ ...latest, run_id: latest.run_id || latest.id });
      } catch {}
    };
    const timer = setInterval(pollRun, 1000);
    pollRun();
    return () => { active = false; clearInterval(timer); };
  }, [latestTestRun?.run_id, latestTestRun?.id, latestTestRun?.status]);

  const handleTogglePause = async () => {
    if (!details) return;
    setActionLoading(true);
    try {
      if (details.status === "active") {
        await operonApi.agents.pauseAgent(details.id);
        setFeedbackMsg({ text: `Agent '${details.name}' paused.`, type: "success" });
      } else {
        await operonApi.agents.activateAgent(details.id);
        setFeedbackMsg({ text: `Agent '${details.name}' activated!`, type: "success" });
      }
      await fetchDetails();
      if (onRefresh) onRefresh();
    } catch (err) {
      setFeedbackMsg({ text: err.message || "Failed to update agent status.", type: "error" });
    } finally {
      setActionLoading(false);
    }
  };

  const handleSaveConfig = async (e) => {
    e.preventDefault();
    setSavingConfig(true);
    setFeedbackMsg({ text: "", type: "" });
    try {
      await operonApi.agents.updateAgent(details.id, {
        name: editForm.name,
        description: editForm.description,
        instructions: editForm.instructions,
        model_config_settings: {
          ...(details.model_config_settings || {}),
          model: editForm.model,
          integration_keys: selectedIntegrationKeys,
        },
        create_new_version: true,
      });
      setFeedbackMsg({ text: "Configuration saved and immutable version bumped successfully.", type: "success" });
      await fetchDetails();
      if (onRefresh) onRefresh();
    } catch (err) {
      setFeedbackMsg({ text: err.message || "Failed to update configuration.", type: "error" });
    } finally {
      setSavingConfig(false);
    }
  };

  const handleSaveToolBindings = async () => {
    if (!details?.id) return;
    setSavingTools(true);
    setFeedbackMsg({ text: "", type: "" });
    try {
      await operonApi.agents.updateAgent(details.id, {
        allowed_actions: selectedToolSlugs,
        create_new_version: true,
      });
      setFeedbackMsg({ text: "Agent tool permissions saved in a new version.", type: "success" });
      await fetchDetails();
      if (onRefresh) onRefresh();
    } catch (err) {
      setFeedbackMsg({ text: err.message || "Could not update this agent's tools.", type: "error" });
    } finally {
      setSavingTools(false);
    }
  };

  const handleSetToolBinding = async (tool, shouldBind) => {
    if (!details?.id || savingTools) return;
    setSavingTools(true);
    setFeedbackMsg({ text: "", type: "" });
    try {
      const nextTools = shouldBind
        ? [...new Set([...selectedToolSlugs, tool.slug])]
        : selectedToolSlugs.filter((slug) => slug !== tool.slug);
      await operonApi.agents.updateAgent(details.id, { allowed_actions: nextTools, create_new_version: true });
      setSelectedToolSlugs(nextTools);
      setFeedbackMsg({ text: `${tool.name} ${shouldBind ? "bound to" : "unbound from"} this agent.`, type: "success" });
      await fetchDetails();
      if (onRefresh) onRefresh();
    } catch (err) {
      setFeedbackMsg({ text: err.message || `Could not update ${tool.name}.`, type: "error" });
    } finally {
      setSavingTools(false);
    }
  };

  const handleConnectMcp = async (event) => {
    event.preventDefault();
    setConnectingMcp(true);
    setMcpConnectError("");
    try {
      await operonApi.toolsAndMcp.connectMcpServer(mcpConnectForm);
      setMcpConnectForm({ name: "", server_url: "", transport_type: "stream", auth_token: "" });
      setFeedbackMsg({ text: "MCP server connected. Review its discovered tools below and bind the ones this agent can use.", type: "success" });
      await fetchDetails();
      if (onRefresh) onRefresh();
    } catch (err) {
      setMcpConnectError(err.message || "Could not connect this MCP server.");
    } finally {
      setConnectingMcp(false);
    }
  };

  const handleBindMcpTool = async (server, tool) => {
    const slug = `mcp_${server.id}_${tool.name}`;
    if (!tool.approved) {
      try {
        await operonApi.toolsAndMcp.approveMcpTool(server.id, tool.id, true);
      } catch (err) {
        setFeedbackMsg({ text: err.message || `Could not approve ${tool.name}.`, type: "error" });
        return;
      }
    }
    await handleSetToolBinding({ slug, name: `${server.name}: ${tool.name}` }, !selectedToolSlugs.includes(slug));
  };

  const handleSaveIntegrationAssignments = async () => {
    if (!details?.id) return;
    setSavingIntegrations(true);
    setFeedbackMsg({ text: "", type: "" });
    try {
      await operonApi.agents.updateAgent(details.id, {
        model_config_settings: {
          ...(details.model_config_settings || {}),
          integration_keys: selectedIntegrationKeys,
        },
        create_new_version: true,
      });
      setFeedbackMsg({ text: "Agent integrations saved in a new version.", type: "success" });
      await fetchDetails();
      if (onRefresh) onRefresh();
    } catch (err) {
      setFeedbackMsg({ text: err.message || "Could not update this agent's integrations.", type: "error" });
    } finally {
      setSavingIntegrations(false);
    }
  };

  const handleConnectIntegration = async (provider) => {
    setIntegrationError("");
    setSavingIntegrations(true);
    try {
      await operonApi.integrations.connect({
        provider_key: provider.key,
        name: provider.name,
        credentials: integrationCredentials[provider.key] || {},
      });
      const nextKeys = [...new Set([...selectedIntegrationKeys, provider.key])];
      await operonApi.agents.updateAgent(details.id, {
        model_config_settings: { ...(details.model_config_settings || {}), integration_keys: nextKeys },
        create_new_version: true,
      });
      setSelectedIntegrationKeys(nextKeys);
      setIntegrationCredentials((current) => ({ ...current, [provider.key]: {} }));
      setConnectingProvider(null);
      setFeedbackMsg({ text: `${provider.name} connected and assigned to this agent.`, type: "success" });
      await fetchDetails();
      if (onRefresh) onRefresh();
    } catch (err) {
      setIntegrationError(err.message || `Could not connect ${provider.name}.`);
    } finally {
      setSavingIntegrations(false);
    }
  };

  const handleSaveDataAccess = async () => {
    if (!details?.id) return;
    setSavingDataAccess(true);
    try {
      await operonApi.agents.updateAgent(details.id, {
        model_config_settings: {
          ...(details.model_config_settings || {}),
          data_source_ids: selectedDataSourceIds,
          knowledge_index_ids: selectedKnowledgeIds,
        },
        create_new_version: true,
      });
      setFeedbackMsg({ text: "Data sources and knowledge bases assigned to this agent.", type: "success" });
      await fetchDetails();
      if (onRefresh) onRefresh();
    } catch (err) {
      setFeedbackMsg({ text: err.message || "Could not save data access for this agent.", type: "error" });
    } finally {
      setSavingDataAccess(false);
    }
  };

  const handleCreateCustomTool = async (event) => {
    event.preventDefault();
    setSavingCustomTool(true);
    setCustomToolError("");
    try {
      const result = await operonApi.toolsAndMcp.createCustomTool({
        agent_id: details.id,
        name: customToolForm.name,
        description: customToolForm.description,
        endpoint_url: customToolForm.endpoint_url,
        method: customToolForm.method,
        parameters: JSON.parse(customToolForm.parameters),
        auth_header: customToolForm.auth_header,
        auth_token: customToolForm.auth_token || null,
      });
      setSelectedToolSlugs((selected) => selected.includes(result.slug) ? selected : [...selected, result.slug]);
      setCustomToolForm({ name: "", description: "", endpoint_url: "", method: "POST", parameters: '{\n  "type": "object",\n  "properties": {},\n  "required": []\n}', auth_header: "Authorization", auth_token: "" });
      setFeedbackMsg({ text: "Custom tool added and bound to this agent.", type: "success" });
      await fetchDetails();
      if (onRefresh) onRefresh();
    } catch (err) {
      setCustomToolError(err.message || "Could not add this custom tool. Check the parameter schema JSON.");
    } finally {
      setSavingCustomTool(false);
    }
  };

  const handleTriggerEvaluation = async () => {
    if (!details?.id) return;
    setRunningEval(true);
    setFeedbackMsg({ text: "", type: "" });
    try {
      const res = await operonApi.evaluations.run({
        agent_id: details.id,
        scenario_id: selectedScenarioId || undefined,
        judge_model: editForm.model,
      });
      setFeedbackMsg({
        text: `Evaluation finished: ${res.status.toUpperCase()} (Judge score: ${res.llm_judge_score ?? "N/A"})`,
        type: res.status === "passed" ? "success" : "error",
      });
      await fetchDetails();
    } catch (err) {
      setFeedbackMsg({ text: err.message || "Evaluation run failed.", type: "error" });
    } finally {
      setRunningEval(false);
    }
  };

  const handleTestAgent = async (e) => {
    e.preventDefault();
    if (!testMessage.trim() || !onTriggerRun) return;
    setTestingAgent(true);
    setTestError("");
    try {
      const mediaFiles = await Promise.all(testMedia.map(async (file) => ({
        name: file.name,
        type: file.type,
        ...(file.type.startsWith("video/")
          ? { frames: await getVideoFrames(file) }
          : { data_url: await readFileAsDataUrl(file) }),
      })));
      const input = currentAgent.template_key === "sales"
        ? { inquiry: testMessage.trim() }
        : currentAgent.template_key === "operations"
          ? { alert_name: testMessage.trim(), log_sample: testMessage.trim() }
          : { subject: testMessage.trim().slice(0, 120), body: testMessage.trim() };
      if (mediaFiles.length) input.media_files = mediaFiles;
      setLatestTestRun({ status: "preparing", input_payload: {
        ...input,
        media_files: mediaFiles.map(({ name, type, frames, data_url }) => ({ name, type, frame_count: frames?.length || Number(Boolean(data_url)) })),
      } });
      const run = await onTriggerRun(currentAgent, input, { openDetails: false });
      if (run) setLatestTestRun(run);
    } catch (err) {
      setTestError(err.message || "The agent test failed. Please try again.");
    } finally {
      setTestingAgent(false);
    }
  };

  // ── Two-Step Double Confirmation Deletion (Section 16) ──────────────────
  const handleExecuteDeleteConfirmed = async () => {
    if (!details?.id) return;
    setDeleting(true);
    try {
      await operonApi.agents.deleteConfirmed(details.id, typedNameConfirm, acknowledgedPermanent);
      setShowDeleteModal(false);
      if (onRefresh) onRefresh();
      if (onBack) onBack();
    } catch (err) {
      setFeedbackMsg({ text: err.message || "Failed to delete agent.", type: "error" });
      setDeleting(false);
    }
  };

  const currentAgent = details || agent;
  const isActive = currentAgent?.status === "active";

  if (loading && !details) {
    return (
      <div className="flex items-center justify-center p-16 text-xs text-slate-500 dark:text-slate-400">
        <RotateCw className="w-4 h-4 animate-spin mr-2 text-blue-600" />
        Loading agent specifications...
      </div>
    );
  }

  return (
    <div className="space-y-6">

      {/* Top Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-4 border-b border-slate-200 dark:border-slate-800">
        <div className="flex items-center gap-3">
          <button
            onClick={onBack}
            className="p-2 rounded-xl border border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200 hover:bg-slate-100 transition"
            aria-label="Back to dashboard"
          >
            <ArrowLeft className="w-4 h-4" />
          </button>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-xl font-bold text-slate-900 dark:text-slate-100">{currentAgent?.name}</h1>
              <span className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold border ${
                isActive
                  ? "bg-emerald-50 text-emerald-700 border-emerald-200"
                  : "bg-slate-100 text-slate-600 dark:text-slate-400 border-slate-200 dark:border-slate-800"
              }`}>
                {currentAgent?.status?.toUpperCase()}
              </span>
              <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-blue-50 text-blue-700 border border-blue-200">
                v{currentAgent?.current_version_number || 1}
              </span>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
              ID: {currentAgent?.id} • Archetype: {currentAgent?.template_key}
            </p>
          </div>
        </div>

        {/* Quick Actions */}
        <div className="flex items-center gap-2">
          <button
            onClick={handleTogglePause}
            disabled={actionLoading}
            className="px-3.5 py-2 rounded-xl border border-slate-300 dark:border-slate-700 text-xs font-semibold text-slate-700 dark:text-slate-300 hover:bg-slate-100 flex items-center gap-1.5 transition"
          >
            {isActive ? <Pause className="w-3.5 h-3.5 text-amber-600" /> : <Play className="w-3.5 h-3.5 text-emerald-600" />}
            <span>{isActive ? "Pause" : "Activate"}</span>
          </button>

          <button
            onClick={() => setActiveTab("test")}
            className="px-4 py-2 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold shadow-xs flex items-center gap-1.5 transition"
          >
            <Play className="w-3.5 h-3.5" />
            <span>Test Agent</span>
          </button>
        </div>
      </div>

      {/* Feedback Alert */}
      {feedbackMsg.text && (
        <div className={`p-3 rounded-xl border text-xs font-medium flex items-center justify-between ${
          feedbackMsg.type === "success"
            ? "bg-emerald-50 border-emerald-200 text-emerald-800"
            : "bg-rose-50 border-rose-200 text-rose-800"
        }`}>
          <span>{feedbackMsg.text}</span>
          <button onClick={() => setFeedbackMsg({ text: "", type: "" })} className="text-slate-400 hover:text-slate-700 dark:hover:text-slate-300 text-xs">Dismiss</button>
        </div>
      )}

      {/* Navigation Tabs (Section 14) */}
      <div className="flex border-b border-slate-200 dark:border-slate-800 overflow-x-auto gap-2">
        {[
          { id: "overview", label: "Overview", icon: Activity },
          { id: "test", label: "Test Agent", icon: Play },
          { id: "runs", label: "Activity & Runs", icon: Clock },
          { id: "evaluations", label: "Evaluations", icon: FileCheck },
          { id: "integrate", label: "Integrate", icon: Code2 },
          { id: "integrations", label: "Integrations", icon: Layers },
          { id: "knowledge", label: "Data & Knowledge", icon: Database },
          { id: "tools", label: "Bound Tools", icon: Wrench },
          { id: "settings", label: "Settings", icon: Sliders },
        ].map((tab) => {
          const Icon = tab.icon;
          const isSelected = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              onClick={() => setActiveTab(tab.id)}
              className={`flex items-center gap-2 px-4 py-2.5 text-xs font-medium border-b-2 transition whitespace-nowrap ${
                isSelected
                  ? "border-blue-600 text-blue-700 font-semibold"
                  : "border-transparent text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100"
              }`}
            >
              <Icon className={`w-4 h-4 ${isSelected ? "text-blue-600" : "text-slate-400"}`} />
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>

      {/* ── TAB 1: OVERVIEW ─────────────────────────────────────────────────── */}
      {activeTab === "integrate" && <AgentIntegratePanel agent={agent} details={details} />}

      {activeTab === "overview" && (
        <div className="space-y-6">
          <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
            <div className="bg-white dark:bg-slate-900 p-5 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs">
              <span className="text-xs text-slate-500 dark:text-slate-400 font-medium block">Total Recorded Runs</span>
              <p className="text-2xl font-bold text-slate-900 dark:text-slate-100 mt-1">{details?.recent_runs?.length || 0}</p>
              <span className="text-[11px] text-slate-400 mt-1 block">From PostgreSQL trace store</span>
            </div>

            <div className="bg-white dark:bg-slate-900 p-5 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs">
              <span className="text-xs text-slate-500 dark:text-slate-400 font-medium block">Evaluation Status</span>
              <p className={`text-2xl font-bold mt-1 ${evalSummary?.passed > 0 ? "text-emerald-600" : "text-slate-700 dark:text-slate-300"}`}>
                {evalSummary?.pass_rate != null && Number.isFinite(Number(evalSummary.pass_rate)) ? `${Number(evalSummary.pass_rate)}%` : "N/A"}
              </p>
              <span className="text-[11px] text-slate-400 mt-1 block">
                {evalSummary?.total_evaluations || 0} benchmark tests run
              </span>
            </div>

            <div className="bg-white dark:bg-slate-900 p-5 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs">
              <span className="text-xs text-slate-500 dark:text-slate-400 font-medium block">Active Version</span>
              <p className="text-2xl font-bold text-blue-600 mt-1">{details?.current_version_number ? `v${details.current_version_number}` : "—"}</p>
              <span className="text-[11px] text-slate-400 mt-1 block">Immutable config version</span>
            </div>

            <div className="bg-white dark:bg-slate-900 p-5 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs">
              <span className="text-xs text-slate-500 dark:text-slate-400 font-medium block">Target Model</span>
              <p className="text-sm font-bold text-slate-900 dark:text-slate-100 mt-2 truncate">
                {details?.model_config_settings?.model || "Not configured"}
              </p>
              <span className="text-[11px] text-slate-400 mt-1 block">Groq Provider</span>
            </div>
          </div>

          {/* Instructions & Prompt Card */}
          <div className="bg-white dark:bg-slate-900 p-6 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs space-y-3">
            <span className="text-xs font-bold text-slate-900 dark:text-slate-100 uppercase tracking-wider block">
              Active Instructions & Operating Rules
            </span>
            <div className="p-4 bg-slate-50 dark:bg-slate-800/60 rounded-xl border border-slate-200 dark:border-slate-800 text-xs text-slate-800 dark:text-slate-200 leading-relaxed font-mono whitespace-pre-wrap">
              {details?.instructions || "No operating instructions configured."}
            </div>
          </div>
        </div>
      )}

      {/* ── TAB 2: ACTIVITY & RUNS ─────────────────────────────────────────── */}
      {activeTab === "runs" && (
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs overflow-hidden">
          <div className="px-6 py-4 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between">
            <h3 className="text-sm font-bold text-slate-900 dark:text-slate-100">Recorded Execution Runs</h3>
            <span className="text-xs text-slate-500 dark:text-slate-400">{details?.recent_runs?.length || 0} runs total</span>
          </div>

          {(!details?.recent_runs || details.recent_runs.length === 0) ? (
            <div className="p-12 text-center text-xs text-slate-500 dark:text-slate-400">
              No executions recorded yet. Click &quot;Trigger Run&quot; to execute this agent.
            </div>
          ) : (
            <div className="divide-y divide-slate-100 text-xs">
              {details.recent_runs.map((r) => (
                <div
                  key={r.id}
                  onClick={() => onOpenRun && onOpenRun(r)}
                  className="px-6 py-3.5 flex items-center justify-between hover:bg-slate-50 dark:hover:bg-slate-800/60 cursor-pointer transition"
                >
                  <div className="flex items-center gap-3">
                    <span className={`w-2 h-2 rounded-full ${r.status === "succeeded" || r.status === "completed" ? "bg-emerald-500" : "bg-blue-500"}`} />
                    <span className="font-mono font-semibold text-slate-900 dark:text-slate-100">{r.id}</span>
                  </div>
                  <div className="flex items-center gap-4 text-slate-500 dark:text-slate-400">
                    <span>{r.latency_ms ? `${r.latency_ms.toFixed(0)}ms` : "—"}</span>
                    <span className="capitalize">{r.status}</span>
                    <span>{r.created_at ? new Date(r.created_at).toLocaleTimeString() : "?"}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {activeTab === "test" && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <form onSubmit={handleTestAgent} className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 space-y-4">
            <div>
              <h3 className="text-sm font-bold text-slate-900 dark:text-slate-100">Send a test message</h3>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">Ask a question, optionally attach images or videos, and watch the run trace update beside this form.</p>
            </div>
            <textarea
              value={testMessage}
              onChange={(e) => setTestMessage(e.target.value)}
              rows={6}
              required
              placeholder="Enter a message or scenario for this agent..."
              className="w-full resize-y rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 p-3 text-sm text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500/20"
            />
            <input ref={mediaInputRef} type="file" accept="image/*,video/*" multiple className="hidden" onChange={(event) => {
              const selected = Array.from(event.target.files || []);
              const tooLarge = selected.find((file) => file.size > 50 * 1024 * 1024);
              if (tooLarge) setTestError(`${tooLarge.name} is over the 50 MB upload limit.`);
              else {
                setTestError("");
                setTestMedia((current) => [...current, ...selected].slice(0, 5));
              }
              event.target.value = "";
            }} />
            <div className="space-y-2">
              <button type="button" onClick={() => mediaInputRef.current?.click()} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs font-semibold text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-800">
                <Paperclip className="h-4 w-4" /> Add images or videos
              </button>
              {testMedia.map((file, index) => <div key={`${file.name}-${file.lastModified}-${index}`} className="flex items-center justify-between gap-2 rounded-lg bg-slate-50 dark:bg-slate-950 px-3 py-2 text-xs">
                <span className="truncate text-slate-700 dark:text-slate-300">{file.name} <span className="text-slate-400">({file.type.startsWith("video/") ? "video, 3 sampled frames" : "image"})</span></span>
                <button type="button" aria-label={`Remove ${file.name}`} onClick={() => setTestMedia((current) => current.filter((_, i) => i !== index))} className="text-slate-400 hover:text-red-500"><X className="h-4 w-4" /></button>
              </div>)}
            </div>
            {testError && <p role="alert" className="text-xs text-red-600 dark:text-red-400">{testError}</p>}
            <button
              type="submit"
              disabled={testingAgent || !testMessage.trim()}
              className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white transition-colors duration-200 hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {testingAgent ? <RotateCw className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
              {testingAgent ? "Running agent..." : "Run"}
            </button>
          </form>
          <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-6 space-y-4">
            <div className="flex items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">This run</h3>
                <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">Actual input, execution steps, and output from the latest test.</p>
              </div>
              {latestTestRun && <span className="rounded-full bg-slate-100 dark:bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-600 dark:text-slate-300">{latestTestRun.status}</span>}
            </div>
            {latestTestRun ? (
              <div className="space-y-4">
                <div>
                  <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-slate-400">Your question</p>
                  <p className="whitespace-pre-wrap rounded-xl bg-blue-50 dark:bg-blue-500/10 p-3 text-sm text-slate-800 dark:text-slate-200">{latestTestRun.input_payload?.body || latestTestRun.input_payload?.inquiry || latestTestRun.input_payload?.log_sample || latestTestRun.input_payload?.alert_name || latestTestRun.input_payload?.subject || "No question text was included in this run."}</p>
                </div>
                <div>
                  <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-slate-400">Input</p>
                  <pre className="max-h-32 overflow-auto rounded-xl bg-slate-50 dark:bg-slate-950 p-3 text-xs text-slate-700 dark:text-slate-300">{JSON.stringify(latestTestRun.input_payload || {}, null, 2)}</pre>
                </div>
                <div>
                  <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-slate-400">Steps recorded</p>
                  {latestTestRun.steps?.length ? <ol className="space-y-2">{latestTestRun.steps.map((step, index) => <li key={step.id || `${step.step_name}-${index}`} className="rounded-lg border border-slate-100 dark:border-slate-800 px-3 py-2 text-xs"><div className="flex items-center justify-between gap-3"><span className="text-slate-700 dark:text-slate-300">{step.step_name || step.name}</span><span className="shrink-0 text-slate-500">{step.status}{step.duration_ms ? ` · ${Math.round(step.duration_ms)} ms` : ""}</span></div>{(step.input_state || step.output_state) && <details className="mt-2"><summary className="cursor-pointer text-[10px] font-medium text-blue-600 dark:text-blue-400">View call details</summary><pre className="mt-2 max-h-36 overflow-auto rounded-lg bg-slate-50 dark:bg-slate-950 p-2 text-[10px] text-slate-600 dark:text-slate-300">{JSON.stringify({ input: step.input_state, output: step.output_state }, null, 2)}</pre></details>}</li>)}</ol> : <p className="rounded-lg bg-slate-50 dark:bg-slate-950 px-3 py-2 text-xs text-slate-500">No execution steps were recorded for this run.</p>}
                </div>
                <div>
                  <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-slate-400">Output</p>
                  <pre className="max-h-40 overflow-auto rounded-xl bg-slate-50 dark:bg-slate-950 p-3 text-xs text-slate-700 dark:text-slate-300">{JSON.stringify(latestTestRun.output_payload || latestTestRun.output || latestTestRun.result || {}, null, 2)}</pre>
                </div>
              </div>
            ) : <p className="rounded-xl border border-dashed border-slate-300 dark:border-slate-700 p-6 text-center text-xs text-slate-500 dark:text-slate-400">Run a test to see its exact payload, recorded steps, and result here.</p>}
          </div>
        </div>
      )}

      {/* ── TAB 3: TRUTHFUL EVALUATIONS (Section 21) ────────────────────────── */}
      {activeTab === "evaluations" && (
        <div className="space-y-6">
          <div className="bg-white dark:bg-slate-900 p-6 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-4 border-b border-slate-100">
              <div>
                <h3 className="text-sm font-bold text-slate-900 dark:text-slate-100">Deterministic & LLM Evaluation Benchmark</h3>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Runs real execution traces and verifies tool calling, refusal of prohibited tools, and judge rubric adherence.
                </p>
              </div>

              <div className="flex items-center gap-2">
                <select
                  value={selectedScenarioId}
                  onChange={(e) => setSelectedScenarioId(e.target.value)}
                  className="px-3 py-2 text-xs rounded-xl border border-slate-300 dark:border-slate-700 focus:outline-none bg-white dark:bg-slate-900"
                >
                  <option value="">Default Archetype Benchmark</option>
                  {evalScenarios.map((s) => (
                    <option key={s.id} value={s.id}>{s.name}</option>
                  ))}
                </select>

                <button
                  onClick={handleTriggerEvaluation}
                  disabled={runningEval}
                  className="px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-xl text-xs font-semibold shadow-xs flex items-center gap-1.5 transition"
                >
                  {runningEval ? <RotateCw className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                  <span>Run Evaluation Test</span>
                </button>
              </div>
            </div>

            {/* Latest Evaluation Result Scorecard */}
            {evalSummary?.latest_result ? (
              <div className="space-y-3">
                <div className="flex items-center justify-between p-4 bg-slate-50 dark:bg-slate-800/60 rounded-xl border border-slate-200 dark:border-slate-800">
                  <div>
                    <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 block">Latest Status</span>
                    <span className={`text-sm font-bold uppercase ${
                      evalSummary.latest_result.status === "passed" ? "text-emerald-600" : "text-rose-600"
                    }`}>
                      {evalSummary.latest_result.status}
                    </span>
                  </div>
                  <div>
                    <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 block">Judge Score</span>
                    <span className="text-sm font-bold text-slate-900 dark:text-slate-100">
                      {typeof evalSummary.latest_result.judge_score === "number" ? `${(evalSummary.latest_result.judge_score * 100).toFixed(0)}%` : "N/A"}
                    </span>
                  </div>
                  <div>
                    <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 block">Judge Reasoning</span>
                    <span className="text-xs text-slate-600 dark:text-slate-400 max-w-sm truncate block">
                      {evalSummary.latest_result.judge_reasoning || "Satisfied policy."}
                    </span>
                  </div>
                </div>

                {/* Individual Deterministic Checks */}
                <div className="space-y-1.5">
                  <span className="text-xs font-bold text-slate-800 dark:text-slate-200 block">Deterministic Evidence Checks</span>
                  {evalSummary.latest_result.deterministic_checks?.map((chk, i) => (
                    <div key={i} className="p-3 bg-white dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-800 flex items-center justify-between text-xs">
                      <div>
                        <span className="font-semibold text-slate-900 dark:text-slate-100 block">{chk.name}</span>
                        <span className="text-[11px] text-slate-500 dark:text-slate-400 font-mono">{chk.evidence}</span>
                      </div>
                      <span className={`font-bold flex items-center gap-1 ${chk.passed ? "text-emerald-600" : "text-rose-600"}`}>
                        {chk.passed ? <Check className="w-4 h-4" /> : <XCircle className="w-4 h-4" />}
                        {chk.passed ? "PASSED" : "FAILED"}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            ) : (
              <div className="p-8 text-center text-xs text-slate-500 dark:text-slate-400">
                No evaluation tests recorded for this agent yet. Click &quot;Run Evaluation Test&quot; above to verify behavior.
              </div>
            )}
          </div>
        </div>
      )}

      {/* ── TAB 4: INTEGRATIONS ─────────────────────────────────────────────── */}
      {activeTab === "integrations" && (
        <div className="bg-white dark:bg-slate-900 p-6 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs space-y-4">
          <h3 className="text-sm font-bold text-slate-900 dark:text-slate-100">Agent Integrations</h3>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Connect integrations for this agent here. Credentials are validated and stored in the workspace vault; you can add integrations later at any time.
          </p>
          {integrationCatalog.length ? (() => {
            const recommendedKeys = new Set(details?.model_config_settings?.integration_keys || []);
            const connectedKeys = new Set(workspaceIntegrations.map((connection) => connection.provider_key));
            const orderedProviders = [...integrationCatalog].sort((a, b) => Number(recommendedKeys.has(b.key)) - Number(recommendedKeys.has(a.key)));
            return <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
              {orderedProviders.map((provider) => {
                const connected = connectedKeys.has(provider.key);
                const assigned = selectedIntegrationKeys.includes(provider.key);
                const recommended = recommendedKeys.has(provider.key);
                const isConnecting = connectingProvider === provider.key;
                return <section key={provider.key} className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-800/50">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h4 className="text-xs font-bold text-slate-900 dark:text-slate-100">{provider.name}</h4>
                        {recommended && <span className="rounded-full bg-blue-100 px-2 py-0.5 text-[10px] font-semibold text-blue-700 dark:bg-blue-500/15 dark:text-blue-300">Recommended</span>}
                        {connected && <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-semibold text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300">Connected</span>}
                      </div>
                      <p className="mt-1 text-[11px] text-slate-600 dark:text-slate-400">{provider.description}</p>
                      {!!provider.tools?.length && <p className="mt-2 text-[10px] text-slate-500">Tools: {provider.tools.join(", ")}</p>}
                    </div>
                    {connected ? <label className="flex shrink-0 items-center gap-2 text-[11px] font-semibold text-slate-700 dark:text-slate-300">
                      <input type="checkbox" checked={assigned} onChange={() => setSelectedIntegrationKeys((keys) => assigned ? keys.filter((key) => key !== provider.key) : [...keys, provider.key])} className="accent-blue-600" />
                      Use for agent
                    </label> : <button type="button" onClick={() => { setConnectingProvider(isConnecting ? null : provider.key); setIntegrationError(""); }} className="shrink-0 rounded-lg border border-blue-200 bg-white px-3 py-1.5 text-[11px] font-semibold text-blue-700 hover:bg-blue-50 dark:border-blue-500/30 dark:bg-slate-900 dark:text-blue-300">{isConnecting ? "Cancel" : "Connect"}</button>}
                  </div>
                  {isConnecting && <form className="mt-4 space-y-3 border-t border-slate-200 pt-3 dark:border-slate-700" onSubmit={(event) => { event.preventDefault(); handleConnectIntegration(provider); }}>
                    {(provider.fields || []).map((field) => <label key={field.key} className="block text-[11px] font-semibold text-slate-700 dark:text-slate-300">
                      {field.label}{field.required && <span className="text-rose-500"> *</span>}
                      <input type={field.type === "password" ? "password" : field.type === "email" ? "email" : "text"} required={!!field.required} placeholder={field.placeholder || ""} value={integrationCredentials[provider.key]?.[field.key] || ""} onChange={(event) => setIntegrationCredentials((current) => ({ ...current, [provider.key]: { ...(current[provider.key] || {}), [field.key]: event.target.value } }))} className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-normal dark:border-slate-700 dark:bg-slate-900" />
                    </label>)}
                    {integrationError && <p role="alert" className="text-[11px] text-rose-600">{integrationError}</p>}
                    <button type="submit" disabled={savingIntegrations} className="rounded-lg bg-blue-600 px-3 py-2 text-[11px] font-semibold text-white disabled:opacity-50">{savingIntegrations ? "Connecting…" : `Connect ${provider.name}`}</button>
                  </form>}
                </section>;
              })}
            </div>;
          })() : <p className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-500 dark:border-slate-800 dark:bg-slate-800/50">Loading integration options…</p>}
          <div className="flex items-center justify-between border-t border-slate-200 pt-4 dark:border-slate-800">
            <p className="text-[11px] text-slate-500">{selectedIntegrationKeys.length} integration{selectedIntegrationKeys.length === 1 ? "" : "s"} assigned to this agent</p>
            <button onClick={handleSaveIntegrationAssignments} disabled={savingIntegrations} className="px-4 py-2 rounded-lg bg-blue-600 text-white text-xs font-semibold disabled:opacity-50">Save integrations</button>
          </div>
        </div>
      )}

      {activeTab === "knowledge" && (
        <div className="space-y-5 rounded-2xl border border-slate-200 bg-white p-6 shadow-xs dark:border-slate-800 dark:bg-slate-900">
          <div>
            <h3 className="text-sm font-bold text-slate-900 dark:text-slate-100">Data Sources & Knowledge Bases</h3>
            <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">Create data sources and knowledge bases in Data & Knowledge, then choose which resources this agent can use.</p>
          </div>
          <section className="space-y-2">
            <h4 className="text-xs font-bold text-slate-800 dark:text-slate-200">Data Sources</h4>
            {dataSourceOptions.length ? <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">{dataSourceOptions.map((source) => <label key={source.id} className="flex cursor-pointer items-center gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-800/60">
              <input type="checkbox" checked={selectedDataSourceIds.includes(source.id)} onChange={() => setSelectedDataSourceIds((ids) => ids.includes(source.id) ? ids.filter((id) => id !== source.id) : [...ids, source.id])} className="accent-blue-600" />
              <span className="min-w-0 flex-1"><span className="block font-semibold text-slate-800 dark:text-slate-200">{source.name}</span><span className="text-[10px] text-slate-500">{source.source_type} · {source.status}</span></span>
            </label>)}</div> : <p className="rounded-lg bg-slate-50 p-3 text-xs text-slate-500 dark:bg-slate-800/60">No data sources yet. Create one from the Data & Knowledge workspace.</p>}
          </section>
          <section className="space-y-2">
            <h4 className="text-xs font-bold text-slate-800 dark:text-slate-200">Knowledge Bases</h4>
            {knowledgeOptions.length ? <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">{knowledgeOptions.map((index) => <label key={index.id} className="flex cursor-pointer items-center gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-800/60">
              <input type="checkbox" checked={selectedKnowledgeIds.includes(index.id)} onChange={() => setSelectedKnowledgeIds((ids) => ids.includes(index.id) ? ids.filter((id) => id !== index.id) : [...ids, index.id])} className="accent-blue-600" />
              <span className="min-w-0 flex-1"><span className="block font-semibold text-slate-800 dark:text-slate-200">{index.name}</span><span className="text-[10px] text-slate-500">{index.doc_count || 0} documents · {index.retrieval_mode || "keyword"}</span></span>
            </label>)}</div> : <p className="rounded-lg bg-slate-50 p-3 text-xs text-slate-500 dark:bg-slate-800/60">No knowledge bases yet. Create one from the Data & Knowledge workspace.</p>}
          </section>
          <div className="flex items-center justify-between border-t border-slate-200 pt-4 dark:border-slate-800">
            <p className="text-[11px] text-slate-500">{selectedDataSourceIds.length} data sources · {selectedKnowledgeIds.length} knowledge bases assigned</p>
            <button type="button" onClick={handleSaveDataAccess} disabled={savingDataAccess} className="rounded-lg bg-blue-600 px-4 py-2 text-xs font-semibold text-white disabled:opacity-50">{savingDataAccess ? "Saving…" : "Save assignments"}</button>
          </div>
        </div>
      )}

      {/* ── TAB 5: BOUND TOOLS ──────────────────────────────────────────────── */}
      {activeTab === "tools" && (
        <div className="bg-white dark:bg-slate-900 p-6 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-slate-900 dark:text-slate-100">Bound Tools for {details?.name || "this agent"}</h3>
            <span className="rounded-full bg-blue-50 px-2.5 py-1 text-[10px] font-semibold text-blue-700 dark:bg-blue-500/10 dark:text-blue-300">{selectedToolSlugs.length} selected</span>
          </div>
          <p className="text-xs text-slate-600 dark:text-slate-400">
            Connect MCP servers and bind individual discovered tools, or bind tools from the registry below. Bindings are saved to this agent.
          </p>
          <section className="space-y-3 rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <div><h4 className="text-xs font-bold text-slate-900 dark:text-slate-100">MCP Servers for this agent</h4><p className="mt-1 text-[11px] text-slate-500">Connect a server, then approve and bind only the tools this agent should call.</p></div>
            <form onSubmit={handleConnectMcp} className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <input required value={mcpConnectForm.name} onChange={(e) => setMcpConnectForm({ ...mcpConnectForm, name: e.target.value })} placeholder="Server name" className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs dark:border-slate-700 dark:bg-slate-900" />
              <input required type="url" value={mcpConnectForm.server_url} onChange={(e) => setMcpConnectForm({ ...mcpConnectForm, server_url: e.target.value })} placeholder="https://mcp.supabase.com/mcp" className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs dark:border-slate-700 dark:bg-slate-900" />
              <select value={mcpConnectForm.transport_type} onChange={(e) => setMcpConnectForm({ ...mcpConnectForm, transport_type: e.target.value })} className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs dark:border-slate-700 dark:bg-slate-900"><option value="stream">Streamable HTTP</option><option value="sse">SSE</option></select>
              <input type="password" value={mcpConnectForm.auth_token} onChange={(e) => setMcpConnectForm({ ...mcpConnectForm, auth_token: e.target.value })} placeholder="Scoped Supabase PAT / server token" className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs dark:border-slate-700 dark:bg-slate-900" />
              <p className="text-[10px] text-slate-500 sm:col-span-2">Enter an MCP endpoint URL, not a website page. For Supabase use https://mcp.supabase.com/mcp and a scoped personal access token.</p>
              {mcpConnectError && <p role="alert" className="text-[11px] text-rose-600 sm:col-span-2">{mcpConnectError}</p>}
              <button type="submit" disabled={connectingMcp} className="w-fit rounded-lg bg-blue-600 px-3 py-2 text-[11px] font-semibold text-white disabled:opacity-50">{connectingMcp ? "Connecting…" : "Connect MCP server"}</button>
            </form>
            {mcpServers.length ? <div className="space-y-3">{mcpServers.map((server) => <div key={server.id} className="rounded-lg bg-slate-50 p-3 dark:bg-slate-800/60">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2"><div><p className="text-xs font-semibold text-slate-900 dark:text-slate-100">{server.name}</p><p className="text-[10px] text-slate-500">{server.server_url} · {server.discovered_tools?.length || 0} tools found</p></div><span className="text-[10px] font-semibold text-emerald-700">{server.status}</span></div>
              {(server.discovered_tools || []).length ? <div className="space-y-2">{server.discovered_tools.map((tool) => {
                const slug = `mcp_${server.id}_${tool.name}`;
                const bound = selectedToolSlugs.includes(slug);
                return <div key={tool.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white p-2.5 dark:border-slate-700 dark:bg-slate-900">
                  <div className="min-w-0"><p className="text-xs font-semibold text-slate-800 dark:text-slate-200">{tool.name}</p><p className="text-[10px] text-slate-500">{tool.approved ? "Approved for workspace" : "Not yet approved"}</p></div>
                  <button type="button" onClick={() => handleBindMcpTool(server, tool)} disabled={savingTools} className={`rounded-lg px-3 py-1.5 text-[10px] font-semibold disabled:opacity-50 ${bound ? "border border-slate-300 text-slate-600 dark:border-slate-700 dark:text-slate-300" : "bg-blue-600 text-white"}`}>{bound ? "Unbind from agent" : tool.approved ? "Bind Tool" : "Approve & Bind Tool"}</button>
                </div>;
              })}</div> : <p className="text-[11px] text-slate-500">No tools were discovered on this server.</p>}
            </div>)}</div> : <p className="text-[11px] text-slate-500">No MCP servers connected yet.</p>}
          </section>
          <form onSubmit={handleCreateCustomTool} className="space-y-3 rounded-xl border border-blue-200 bg-blue-50/50 p-4 dark:border-blue-500/20 dark:bg-blue-500/5">
            <div><h4 className="text-xs font-bold text-slate-900 dark:text-slate-100">Add a custom API tool</h4><p className="mt-1 text-[11px] text-slate-600 dark:text-slate-400">Define an HTTPS endpoint and input schema. The agent model can call this tool during its response.</p></div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <input required value={customToolForm.name} onChange={(e) => setCustomToolForm({ ...customToolForm, name: e.target.value })} placeholder="Tool name" className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs dark:border-slate-700 dark:bg-slate-900" />
              <div className="flex gap-2"><select value={customToolForm.method} onChange={(e) => setCustomToolForm({ ...customToolForm, method: e.target.value })} className="rounded-lg border border-slate-300 bg-white px-2 py-2 text-xs dark:border-slate-700 dark:bg-slate-900"><option>POST</option><option>PUT</option><option>PATCH</option></select><input required type="url" value={customToolForm.endpoint_url} onChange={(e) => setCustomToolForm({ ...customToolForm, endpoint_url: e.target.value })} placeholder="https://api.example.com/action" className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs dark:border-slate-700 dark:bg-slate-900" /></div>
            </div>
            <textarea required rows={2} value={customToolForm.description} onChange={(e) => setCustomToolForm({ ...customToolForm, description: e.target.value })} placeholder="Describe when the agent should call this tool" className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs dark:border-slate-700 dark:bg-slate-900" />
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <textarea required rows={5} value={customToolForm.parameters} onChange={(e) => setCustomToolForm({ ...customToolForm, parameters: e.target.value })} aria-label="Tool input JSON schema" className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 font-mono text-[11px] dark:border-slate-700 dark:bg-slate-900" />
              <div className="space-y-2"><input value={customToolForm.auth_header} onChange={(e) => setCustomToolForm({ ...customToolForm, auth_header: e.target.value })} placeholder="Authorization header name" className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs dark:border-slate-700 dark:bg-slate-900" /><input type="password" value={customToolForm.auth_token} onChange={(e) => setCustomToolForm({ ...customToolForm, auth_token: e.target.value })} placeholder="Optional API token" className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs dark:border-slate-700 dark:bg-slate-900" /><p className="text-[10px] text-slate-500">The token is encrypted before it is stored.</p></div>
            </div>
            {customToolError && <p role="alert" className="text-[11px] text-rose-600">{customToolError}</p>}
            <button type="submit" disabled={savingCustomTool} className="rounded-lg bg-blue-600 px-3 py-2 text-[11px] font-semibold text-white disabled:opacity-50">{savingCustomTool ? "Adding…" : "Add and bind tool"}</button>
          </form>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            {availableTools.length ? availableTools.map((tool) => {
              const checked = selectedToolSlugs.includes(tool.slug);
              return (
                <div key={tool.slug} className="flex items-start gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-800/60">
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => setSelectedToolSlugs((selected) =>
                      checked
                        ? selected.filter((slug) => slug !== tool.slug)
                        : [...selected, tool.slug],
                    )}
                    className="mt-0.5 accent-blue-600"
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block font-semibold text-slate-900 dark:text-slate-100">{tool.name}</span>
                    <span className="mt-1 block text-[11px] text-slate-600 dark:text-slate-400">{tool.description}</span>
                    <span className="mt-1 block font-mono text-[10px] text-slate-500 dark:text-slate-500">{tool.slug}</span>
                  </span>
                  <button type="button" onClick={() => handleSetToolBinding(tool, !checked)} disabled={savingTools} className={`shrink-0 rounded-lg px-2.5 py-1.5 text-[10px] font-bold disabled:opacity-50 ${checked ? "border border-slate-300 bg-white text-slate-600 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300" : "bg-blue-600 text-white"}`}>
                    {checked ? "Unbind Tool" : "Bind Tool"}
                  </button>
                </div>
              );
            }) : (
              <p className="col-span-full text-slate-500 dark:text-slate-400">
                No ready-to-use tools yet. Connect an MCP server above or add tools from the registry.
              </p>
            )}
          </div>
          <div className="flex justify-end border-t border-slate-200 pt-4 dark:border-slate-800">
            <button
              type="button"
              onClick={handleSaveToolBindings}
              disabled={savingTools}
              className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-blue-700 disabled:opacity-50"
            >
              {savingTools && <RotateCw className="h-3.5 w-3.5 animate-spin" />}
              Save Tool Bindings
            </button>
          </div>
        </div>
      )}

      {/* ── TAB 6: SETTINGS & DELIBERATE DELETION (Section 15, 16) ───────────── */}
      {activeTab === "settings" && (
        <div className="space-y-6">
          <form onSubmit={handleSaveConfig} className="bg-white dark:bg-slate-900 p-6 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs space-y-4">
            <h3 className="text-sm font-bold text-slate-900 dark:text-slate-100 pb-3 border-b border-slate-100">
              Agent Parameters & Versioning
            </h3>

            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 uppercase tracking-wider mb-1">Agent Name</label>
              <input
                type="text"
                value={editForm.name}
                onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                className="w-full px-3.5 py-2 text-xs rounded-xl border border-slate-300 dark:border-slate-700 focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white dark:bg-slate-900"
              />
            </div>

            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 uppercase tracking-wider mb-1">Description</label>
              <input
                type="text"
                value={editForm.description}
                onChange={(e) => setEditForm({ ...editForm, description: e.target.value })}
                className="w-full px-3.5 py-2 text-xs rounded-xl border border-slate-300 dark:border-slate-700 focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white dark:bg-slate-900"
              />
            </div>

            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 uppercase tracking-wider mb-1">Operating Instructions</label>
              <textarea
                rows={4}
                value={editForm.instructions}
                onChange={(e) => setEditForm({ ...editForm, instructions: e.target.value })}
                className="w-full px-3.5 py-2 text-xs rounded-xl border border-slate-300 dark:border-slate-700 focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white dark:bg-slate-900"
              />
            </div>

            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 uppercase tracking-wider mb-1">Groq Model Selection</label>
              <select
                value={editForm.model}
                onChange={(e) => setEditForm({ ...editForm, model: e.target.value })}
                className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300 dark:border-slate-700 focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white dark:bg-slate-900"
              >
                <option value="openai/gpt-oss-120b">openai/gpt-oss-120b</option>
                <option value="openai/gpt-oss-20b">openai/gpt-oss-20b</option>
              </select>
            </div>

            <div className="pt-3 border-t border-slate-100 flex justify-end">
              <button
                type="submit"
                disabled={savingConfig}
                className="px-5 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-xl text-xs font-semibold shadow-xs flex items-center gap-1.5 transition"
              >
                {savingConfig && <RotateCw className="w-3.5 h-3.5 animate-spin" />}
                <Save className="w-3.5 h-3.5" />
                <span>Save New Version</span>
              </button>
            </div>
          </form>

          {/* Danger Zone: Deliberate Two-Step Deletion (Section 16) */}
          <div className="bg-rose-50/50 p-6 rounded-2xl border border-rose-200 space-y-3">
            <h4 className="text-xs font-bold text-rose-900 uppercase tracking-wider">Danger Zone</h4>
            <p className="text-xs text-rose-700">
              Permanently deactivates and archives this agent instance. Shared workspace integration credentials remain intact.
            </p>
            <button
              type="button"
              onClick={() => {
                setDeleteStep(1);
                setTypedNameConfirm("");
                setAcknowledgedPermanent(false);
                setShowDeleteModal(true);
              }}
              className="px-4 py-2 bg-rose-600 hover:bg-rose-700 text-white rounded-xl text-xs font-semibold shadow-xs flex items-center gap-1.5 transition"
            >
              <Trash2 className="w-3.5 h-3.5" />
              <span>Delete Agent</span>
            </button>
          </div>
        </div>
      )}

      {/* ── DELIBERATE DOUBLE-CONFIRMATION DELETION MODAL (Section 16) ──────── */}
      {showDeleteModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-xs animate-fade-in">
          <div className="bg-white dark:bg-slate-900 rounded-2xl max-w-md w-full p-6 shadow-2xl border border-slate-200 dark:border-slate-800 space-y-4">

            {deleteStep === 1 ? (
              <>
                <div className="w-10 h-10 rounded-xl bg-rose-50 border border-rose-200 flex items-center justify-center text-rose-600">
                  <AlertTriangle className="w-5 h-5" />
                </div>
                <h3 className="text-base font-bold text-slate-900 dark:text-slate-100">Delete this agent?</h3>
                <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">
                  This action will permanently remove the agent from your active workspace and may affect scheduled runs, tool bindings, and associated configuration. This action cannot be undone.
                </p>
                <div className="flex justify-end gap-2 pt-3 border-t border-slate-100">
                  <button
                    onClick={() => setShowDeleteModal(false)}
                    className="px-4 py-2 rounded-xl border border-slate-300 dark:border-slate-700 text-xs font-semibold text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800/60 transition"
                  >
                    Cancel
                  </button>
                  <button
                    onClick={() => setDeleteStep(2)}
                    className="px-4 py-2 bg-rose-600 hover:bg-rose-700 text-white rounded-xl text-xs font-semibold shadow-xs transition"
                  >
                    Continue to Confirmation
                  </button>
                </div>
              </>
            ) : (
              <>
                <div className="w-10 h-10 rounded-xl bg-rose-50 border border-rose-200 flex items-center justify-center text-rose-600">
                  <Shield className="w-5 h-5" />
                </div>
                <h3 className="text-base font-bold text-slate-900 dark:text-slate-100">Type exact name to confirm</h3>
                <p className="text-xs text-slate-600 dark:text-slate-400">
                  Please type <strong className="font-mono text-slate-900 dark:text-slate-100 select-all">{currentAgent?.name}</strong> to confirm deletion:
                </p>

                <input
                  type="text"
                  placeholder={currentAgent?.name}
                  value={typedNameConfirm}
                  onChange={(e) => setTypedNameConfirm(e.target.value)}
                  className="w-full px-3.5 py-2 text-xs rounded-xl border border-slate-300 dark:border-slate-700 focus:outline-none focus:ring-2 focus:ring-rose-500 bg-white dark:bg-slate-900"
                />

                <label className="flex items-start gap-2 text-xs text-slate-700 dark:text-slate-300 cursor-pointer pt-1">
                  <input
                    type="checkbox"
                    checked={acknowledgedPermanent}
                    onChange={(e) => setAcknowledgedPermanent(e.target.checked)}
                    className="rounded text-rose-600 mt-0.5"
                  />
                  <span>I understand that this action is permanent and cannot be reversed.</span>
                </label>

                <div className="flex justify-end gap-2 pt-3 border-t border-slate-100">
                  <button
                    onClick={() => setShowDeleteModal(false)}
                    className="px-4 py-2 rounded-xl border border-slate-300 dark:border-slate-700 text-xs font-semibold text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800/60 transition"
                  >
                    Cancel
                  </button>
                  <button
                    disabled={typedNameConfirm.trim() !== currentAgent?.name?.trim() || !acknowledgedPermanent || deleting}
                    onClick={handleExecuteDeleteConfirmed}
                    className="px-4 py-2 bg-rose-600 hover:bg-rose-700 text-white rounded-xl text-xs font-bold shadow-xs disabled:opacity-40 flex items-center gap-1.5 transition"
                  >
                    {deleting && <RotateCw className="w-3.5 h-3.5 animate-spin" />}
                    <span>Delete Agent</span>
                  </button>
                </div>
              </>
            )}

          </div>
        </div>
      )}

    </div>
  );
}

