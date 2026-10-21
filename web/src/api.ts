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
  mode?: 'plan' | 'apply';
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

export function sendAgentMessage(
  sessionId: string,
  content: string,
  attachments: AttachmentInput[] = [],
  targetSlideId?: string | null,
): Promise<AgentRun> {
  return request<AgentRun>(`/api/v1/agent/sessions/${sessionId}/messages`, {
    method: 'POST',
    body: JSON.stringify({
      content,
      attachments,
      target_slide_id: targetSlideId ?? null,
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
  options: { after?: number; retries?: number } = {},
): Promise<AgentRun> {
  let after = options.after ?? 0;
  let retries = options.retries ?? 3;

  while (true) {
    let callbackThrew = false;
    try {
      const headers: Record<string, string> = { Accept: 'text/event-stream' };
      if (after > 0) headers['Last-Event-ID'] = String(after);
      const response = await fetch(`${API_BASE}/api/v1/agent/runs/${runId}/events?after=${after}`, { headers });
      if (!response.ok || !response.body) {
        throw new Error((await response.text()) || `SSE request failed: ${response.status}`);
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const chunk = await reader.read();
        buffer += decoder.decode(chunk.value ?? new Uint8Array(), { stream: !chunk.done });
        const frames = buffer.split(/\n\n/);
        buffer = frames.pop() ?? '';
        for (const frame of frames) {
          const eventType = frame.match(/^event:\s*(.+)$/m)?.[1]?.trim();
          const sequence = Number(frame.match(/^id:\s*(\d+)$/m)?.[1] ?? 0);
          const dataLine = frame.match(/^data:\s*(.*)$/m)?.[1] ?? '{}';
          if (!eventType) continue;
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
        await new Promise((resolve) => setTimeout(resolve, 1000));
        continue;
      }
      return finalRun;
    } catch (error) {
      if (callbackThrew || retries <= 0) throw error;
      retries -= 1;
      await new Promise((resolve) => setTimeout(resolve, 1000 * (3 - retries)));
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

