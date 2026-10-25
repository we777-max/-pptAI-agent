import type { Deck, DeckIR, Job, Project } from './types';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, '') ?? 'http://127.0.0.1:8010';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(detail || `API request failed: ${response.status}`);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export function createProject(name: string): Promise<Project> {
  return request<Project>('/api/v1/projects', { method: 'POST', body: JSON.stringify({ name }) });
}

export function createDeck(projectId: string, title: string, ir: DeckIR): Promise<Deck> {
  return request<Deck>('/api/v1/decks', {
    method: 'POST',
    body: JSON.stringify({ project_id: projectId, title, ir }),
  });
}

export function getDeck(deckId: string): Promise<Deck> {
  return request(`/api/v1/decks/${deckId}`);
}

export type DeckVersionInfo = {
  id: string;
  deck_id: string;
  version: number;
  label: string;
  created_by_run_id?: string | null;
  created_at?: string | null;
};

export function listDeckVersions(deckId: string): Promise<DeckVersionInfo[]> {
  return request(`/api/v1/decks/${deckId}/versions`);
}

export function restoreDeckVersion(deckId: string, version: number): Promise<Deck> {
  return request(`/api/v1/decks/${deckId}/versions/${version}/restore`, { method: 'POST' });
}

export function deleteDeck(deckId: string): Promise<void> {
  return request(`/api/v1/decks/${deckId}`, { method: 'DELETE' });
}

export function getProjectHistory(projectId: string): Promise<Deck[]> {
  return request<Deck[]>(`/api/v1/projects/${projectId}/history`);
}

export type AgentSession = {
  id: string;
  project_id: string;
  deck_id: string;
  status: string;
};

export type AgentRun = {
  id: string;
  session_id: string;
  deck_id: string;
  status: string;
  mode?: 'plan' | 'apply' | 'chat';
  current_step?: string | null;
  error?: string | null;
  plan_json?: { outline?: AgentPlan; generated_by?: string } | null;
};

export type AgentPlanSlide = {
  layout?: 'cover' | 'section' | 'content' | string;
  title?: string;
  subtitle?: string;
  bullets?: string[];
  notes?: string | null;
};

export type AgentPlan = {
  title?: string;
  slides: AgentPlanSlide[];
};

export type AgentEvent = {
  event_type: string;
  sequence: number;
  payload: Record<string, any>;
};

export function updateDeck(deckId: string, payload: { title?: string; ir?: DeckIR }): Promise<Deck> {
  return request<Deck>(`/api/v1/decks/${deckId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
}

export function createAgentSession(projectId: string, deckId: string): Promise<AgentSession> {
  return request<AgentSession>('/api/v1/agent/sessions', {
    method: 'POST',
    body: JSON.stringify({ project_id: projectId, deck_id: deckId }),
  });
}

export type PersistedAgentMessage = {
  id: string;
  session_id: string;
  role: 'user' | 'assistant';
  content: string;
};

export function listDeckAgentSessions(deckId: string): Promise<AgentSession[]> {
  return request<AgentSession[]>(`/api/v1/decks/${deckId}/agent/sessions`);
}

export function listAgentMessages(sessionId: string): Promise<PersistedAgentMessage[]> {
  return request<PersistedAgentMessage[]>(`/api/v1/agent/sessions/${sessionId}/messages`);
}

export type AttachmentInput = {
  id?: string;
  name: string;
  size: number;
  content_type: string;
};

export type UploadedAttachment = {
  id: string;
  name: string;
  size: number;
  content_type: string;
  preview?: string | null;
};

export type AgentStreamStatus = {
  state: 'connecting' | 'connected' | 'heartbeat' | 'reconnecting' | 'disconnected';
  attempt?: number;
  delayMs?: number;
};

export function sendAgentMessage(
  sessionId: string,
  content: string,
  attachments: AttachmentInput[] = [],
  targetSlideId?: string | null,
  skillNames: string[] = [],
  styleTemplate?: string | null,
  region?: { x: number; y: number; w: number; h: number } | null,
): Promise<AgentRun> {
  return request<AgentRun>(`/api/v1/agent/sessions/${sessionId}/messages`, {
    method: 'POST',
    body: JSON.stringify({
      content,
      attachments,
      target_slide_id: targetSlideId ?? null,
      skill_names: skillNames,
      style_template: styleTemplate ?? null,
      region: region ?? null,
    }),
  });
}

export async function uploadAttachment(file: File): Promise<UploadedAttachment> {
  const form = new FormData();
  form.append('file', file);
  const response = await fetch(`${API_BASE}/api/v1/attachments`, {
    method: 'POST',
    body: form,
  });
  if (!response.ok) {
    throw new Error((await response.text()) || `Upload failed: ${response.status}`);
  }
  return response.json() as Promise<UploadedAttachment>;
}

export function getAgentRun(runId: string): Promise<AgentRun> {
  return request<AgentRun>(`/api/v1/agent/runs/${runId}`);
}

export function confirmAgentRun(runId: string): Promise<AgentRun> {
  return request<AgentRun>(`/api/v1/agent/runs/${runId}/confirm`, { method: 'POST' });
}

// awaiting_confirmation 不是终态，但本轮 SSE 应该在方案推送后停下，等用户确认。
const STOP_RUN_STATUSES = new Set(['completed', 'failed', 'canceled', 'awaiting_confirmation']);

export async function streamAgentEvents(
  runId: string,
  onEvent: (event: AgentEvent) => void,
  options: {
    after?: number;
    retries?: number;
    idleTimeoutMs?: number;
    onStatus?: (status: AgentStreamStatus) => void;
  } = {},
): Promise<AgentRun> {
  let after = options.after ?? 0;
  let retries = options.retries ?? 5;
  let reconnectAttempt = 0;
  const idleTimeoutMs = options.idleTimeoutMs ?? 30000;

  while (true) {
    let callbackThrew = false;
    const controller = new AbortController();
    let idleTimer: number | undefined;
    const refreshIdleTimer = () => {
      if (idleTimer !== undefined) window.clearTimeout(idleTimer);
      idleTimer = window.setTimeout(() => controller.abort(), idleTimeoutMs);
    };
    try {
      options.onStatus?.({ state: reconnectAttempt ? 'reconnecting' : 'connecting', attempt: reconnectAttempt || undefined });
      const headers: Record<string, string> = { Accept: 'text/event-stream' };
      if (after > 0) headers['Last-Event-ID'] = String(after);
      refreshIdleTimer();
      const response = await fetch(`${API_BASE}/api/v1/agent/runs/${runId}/events?after=${after}`, { headers, signal: controller.signal });
      if (!response.ok || !response.body) {
        throw new Error((await response.text()) || `SSE request failed: ${response.status}`);
      }
      options.onStatus?.({ state: 'connected', attempt: reconnectAttempt || undefined });
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const chunk = await reader.read();
        refreshIdleTimer();
        buffer += decoder.decode(chunk.value ?? new Uint8Array(), { stream: !chunk.done });
        const frames = buffer.split(/\n\n/);
        buffer = frames.pop() ?? '';
        for (const frame of frames) {
          const eventType = frame.match(/^event:\s*(.+)$/m)?.[1]?.trim();
          const sequence = Number(frame.match(/^id:\s*(\d+)$/m)?.[1] ?? 0);
          const dataLine = frame.match(/^data:\s*(.*)$/m)?.[1] ?? '{}';
          if (!eventType) {
            if (frame.startsWith(':')) options.onStatus?.({ state: 'heartbeat' });
            continue;
          }
          try {
            onEvent({ event_type: eventType, sequence, payload: JSON.parse(dataLine) });
          } catch (error) {
            callbackThrew = true;
            throw error;
          }
          after = Math.max(after, sequence);
        }
        if (chunk.done) break;
      }

      const finalRun = await getAgentRun(runId);
      if (!STOP_RUN_STATUSES.has(finalRun.status) && retries > 0) {
        retries -= 1;
        reconnectAttempt += 1;
        const delayMs = Math.min(8000, 600 * 2 ** (reconnectAttempt - 1));
        options.onStatus?.({ state: 'reconnecting', attempt: reconnectAttempt, delayMs });
        await new Promise((resolve) => setTimeout(resolve, delayMs));
        continue;
      }
      options.onStatus?.({ state: 'disconnected' });
      return finalRun;
    } catch (error) {
      if (callbackThrew || retries <= 0) throw error;
      retries -= 1;
      reconnectAttempt += 1;
      const delayMs = Math.min(8000, 600 * 2 ** (reconnectAttempt - 1));
      options.onStatus?.({ state: 'reconnecting', attempt: reconnectAttempt, delayMs });
      await new Promise((resolve) => setTimeout(resolve, delayMs));
    } finally {
      if (idleTimer !== undefined) window.clearTimeout(idleTimer);
      controller.abort();
    }
  }
}

export function deckDownloadUrl(deckId: string): string {
  return `${API_BASE}/api/v1/decks/${deckId}/download`;
}

export function generateDeck(deckId: string): Promise<Job> {
  return request<Job>(`/api/v1/decks/${deckId}/generate`, { method: 'POST' });
}

export function getJob(jobId: string): Promise<Job> {
  return request<Job>(`/api/v1/jobs/${jobId}`);
}

export async function waitForJob(
  jobId: string,
  options: { intervalMs?: number; timeoutMs?: number } = {},
): Promise<Job> {
  const interval = options.intervalMs ?? 800;
  const deadline = Date.now() + (options.timeoutMs ?? 120000);
  while (Date.now() < deadline) {
    const job = await getJob(jobId);
    if (job.status === 'completed' || job.status === 'failed' || job.status === 'canceled') {
      return job;
    }
    await new Promise((resolve) => setTimeout(resolve, interval));
  }
  throw new Error('PPTX 渲染超时');
}

export function docsUrl(): string {
  return `${API_BASE}/docs`;
}

export type KnowledgeDocument = { id: string; project_id?: string | null; title: string; source_type: string; source_name?: string | null; status: string; metadata_json: Record<string, any> };
export type SearchHit = { id: string; title: string; content: string; score: number; source?: string | null; metadata: Record<string, any> };
export type AgentMemory = { id: string; key: string; memory_type: string; content: string; tags_json: string[]; importance: number };
export type BrandAsset = { id: string; name: string; asset_type: string; value_json: Record<string, any>; attachment_id?: string | null; enabled: boolean };
export type AgentSkill = { id: string; name: string; description: string; instructions: string; input_schema_json: Record<string, any>; allowed_roles_json: string[]; enabled: boolean; source: string; when_to_use?: string | null; category?: string | null };
export type SkillCatalogItem = { name: string; description: string; category: string; when_to_use: string; keywords: string[]; allowed_roles: string[]; recommended: boolean; installed: boolean; enabled: boolean; skill_id?: string | null; source: string; match_score?: number };
export type McpServer = { id: string; name: string; endpoint: string; transport: string; enabled: boolean; status: string; last_error?: string | null };
export type McpTool = { id: string; server_id: string; name: string; description: string; input_schema_json: Record<string, any>; enabled: boolean; allowed_roles_json: string[] };

export function listKnowledge(): Promise<KnowledgeDocument[]> { return request('/api/v1/knowledge'); }
export function createKnowledge(title: string, content: string): Promise<KnowledgeDocument> {
  return request('/api/v1/knowledge', { method: 'POST', body: JSON.stringify({ title, content }) });
}
export function searchKnowledge(query: string): Promise<SearchHit[]> {
  return request('/api/v1/knowledge/search', { method: 'POST', body: JSON.stringify({ query, limit: 8 }) });
}
export function deleteKnowledge(id: string): Promise<void> { return request(`/api/v1/knowledge/${id}`, { method: 'DELETE' }); }

export function importAttachmentToKnowledge(attachmentId: string, title?: string): Promise<KnowledgeDocument> {
  return request('/api/v1/knowledge/from-attachment', {
    method: 'POST',
    body: JSON.stringify({ attachment_id: attachmentId, title: title ?? null }),
  });
}

export function listMemories(): Promise<AgentMemory[]> { return request('/api/v1/memories'); }
export function createMemory(key: string, content: string): Promise<AgentMemory> {
  return request('/api/v1/memories', { method: 'POST', body: JSON.stringify({ key, content, memory_type: 'preference', importance: 0.8 }) });
}
export function deleteMemory(id: string): Promise<void> { return request(`/api/v1/memories/${id}`, { method: 'DELETE' }); }

export function listBrandAssets(): Promise<BrandAsset[]> { return request('/api/v1/brand-assets'); }
export function createBrandAsset(name: string, assetType: string, text: string, value?: Record<string, any>): Promise<BrandAsset> {
  return request('/api/v1/brand-assets', { method: 'POST', body: JSON.stringify({ name, asset_type: assetType, value: value ?? { text }, enabled: true }) });
}
export function updateBrandAsset(id: string, payload: { enabled?: boolean; name?: string; value?: Record<string, any> }): Promise<BrandAsset> {
  return request(`/api/v1/brand-assets/${id}`, { method: 'PATCH', body: JSON.stringify(payload) });
}
export function deleteBrandAsset(id: string): Promise<void> { return request(`/api/v1/brand-assets/${id}`, { method: 'DELETE' }); }

export function listSkills(): Promise<AgentSkill[]> { return request('/api/v1/skills'); }

export type StyleTemplate = {
  id: string;
  name: string;
  theme: string;
  description: string;
  keywords: string[];
  palette: Record<string, string>;
  display_font: string;
  body_font: string;
};

export function listTemplates(): Promise<StyleTemplate[]> { return request('/api/v1/templates'); }

export type ModelProviderInfo = {
  id: string;
  name: string;
  display_name: string;
  base_url: string;
  model: string;
  enabled: boolean;
  is_active: boolean;
  has_key: boolean;
  key_hint?: string | null;
  updated_at?: string | null;
};

export function listModelProviders(): Promise<ModelProviderInfo[]> {
  return request('/api/v1/model-providers');
}

export function createModelProvider(payload: { name: string; display_name: string; base_url: string; api_key?: string; model?: string }): Promise<ModelProviderInfo> {
  return request('/api/v1/model-providers', { method: 'POST', body: JSON.stringify(payload) });
}

export function updateModelProvider(id: string, payload: { display_name?: string; base_url?: string; api_key?: string; model?: string; enabled?: boolean; is_active?: boolean }): Promise<ModelProviderInfo> {
  return request(`/api/v1/model-providers/${id}`, { method: 'PATCH', body: JSON.stringify(payload) });
}

export function deleteModelProvider(id: string): Promise<void> {
  return request(`/api/v1/model-providers/${id}`, { method: 'DELETE' });
}

export function testModelProvider(id: string): Promise<{ ok: boolean; latency_ms: number; reply?: string; error?: string }> {
  return request(`/api/v1/model-providers/${id}/test`, { method: 'POST' });
}
export function createSkill(payload: { name: string; description: string; instructions: string; allowed_roles: string[]; category?: string; when_to_use?: string; keywords?: string[]; model_invocable?: boolean; user_invocable?: boolean }): Promise<AgentSkill> {
  return request('/api/v1/skills', { method: 'POST', body: JSON.stringify(payload) });
}
export function updateSkill(id: string, payload: { enabled?: boolean; description?: string; instructions?: string; allowed_roles?: string[]; category?: string; when_to_use?: string; keywords?: string[]; model_invocable?: boolean; user_invocable?: boolean }): Promise<AgentSkill> {
  return request(`/api/v1/skills/${id}`, { method: 'PATCH', body: JSON.stringify(payload) });
}
export function listSkillCatalog(): Promise<SkillCatalogItem[]> { return request('/api/v1/skills/catalog'); }
export function installCatalogSkill(name: string): Promise<AgentSkill> {
  return request(`/api/v1/skills/catalog/${encodeURIComponent(name)}/install`, { method: 'POST' });
}
export function recommendSkills(query: string): Promise<SkillCatalogItem[]> {
  return request('/api/v1/skills/recommend', { method: 'POST', body: JSON.stringify({ query, limit: 6 }) });
}

export function listMcpServers(): Promise<McpServer[]> { return request('/api/v1/mcp/servers'); }
export function createMcpServer(name: string, endpoint: string): Promise<McpServer> {
  return request('/api/v1/mcp/servers', { method: 'POST', body: JSON.stringify({ name, endpoint, transport: 'http', enabled: false }) });
}
export function updateMcpServer(id: string, payload: { enabled?: boolean; endpoint?: string }): Promise<McpServer> {
  return request(`/api/v1/mcp/servers/${id}`, { method: 'PATCH', body: JSON.stringify(payload) });
}
export function discoverMcpTools(id: string): Promise<McpTool[]> { return request(`/api/v1/mcp/servers/${id}/discover`, { method: 'POST' }); }
export function listMcpTools(): Promise<McpTool[]> { return request('/api/v1/mcp/tools'); }
export function updateMcpTool(id: string, payload: { enabled?: boolean; allowed_roles?: string[] }): Promise<McpTool> {
  return request(`/api/v1/mcp/tools/${id}`, { method: 'PATCH', body: JSON.stringify(payload) });
}

