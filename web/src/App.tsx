import { useEffect, useMemo, useRef, useState, type ChangeEvent, type CSSProperties, type FormEvent, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent } from 'react';
import type { DeckIR, Frame, ImageElement, Job, ShapeElement, SlideElement, SlideIR, TextElement } from './types';
import { confirmAgentRun, createAgentSession, createDeck, createProject, deckDownloadUrl, deleteDeck, generateDeck, getDeck, getProjectHistory, importAttachmentToKnowledge, listAgentMessages, listDeckAgentSessions, listDeckVersions, listModelProviders, listSkills, listTemplates, restoreDeckVersion, sendAgentMessage, streamAgentEvents, testModelProvider, updateDeck, updateModelProvider, uploadAttachment, waitForJob } from './api';
import type { AgentEvent, AgentPlan, AgentSkill, AgentStreamStatus, DeckVersionInfo, ModelProviderInfo, StyleTemplate } from './api';
import { ResourceHub, type ResourceSection } from './ResourceHub';

const PROJECT_STORAGE_KEY = 'ppt-agent-project-id';
const DECK_STORAGE_KEY = 'ppt-agent-local-deck';
const SERVER_PROJECT_STORAGE_KEY = 'ppt-agent-server-project-id';
const HISTORY_STORAGE_KEY = 'ppt-agent-history';
const ACTIVE_SERVER_DECK_STORAGE_KEY = 'ppt-agent-active-server-deck-id';
const ACTIVE_AGENT_SESSION_STORAGE_KEY = 'ppt-agent-active-agent-session-id';
const ACTIVE_HISTORY_ENTRY_STORAGE_KEY = 'ppt-agent-active-history-entry-id';

// 播放视图沿用编辑画布的 830px 基准宽度，元素字号与位置无需重新换算。
const PRESENT_BASE_WIDTH = 830;
const PRESENT_BASE_HEIGHT = (PRESENT_BASE_WIDTH * 9) / 16;

type CanvasMode = 'edit' | 'preview';
type ImageAsset = { src: string; width: number; height: number };
// localStorage 只有几 MB，插入的图片先按最大边长缩放再存，避免配额溢出。
const MAX_STORED_IMAGE_BYTES = 1_200_000;

type AgentMessage = { role: 'user' | 'agent'; text: string };
type AgentAttachment = { localId: string; id?: string; name: string; size: number; type: string; uploading?: boolean };
type AgentScope = 'slide' | 'deck';
type PendingPlan = { runId: string; plan: AgentPlan; after: number; status: 'pending' | 'generating' };
type HistoryEntry = {
  id: string;
  title: string;
  deck: DeckIR;
  savedAt: string;
  messages?: AgentMessage[];
  serverDeckId?: string;
  serverProjectId?: string;
  agentSessionId?: string;
};
type AgentTrace = { label: string; detail: string; elapsedMs?: number; tone?: 'warning' | 'success' };
type MentionItem = { kind: 'template' | 'skill'; label: string; template?: StyleTemplate; skill?: AgentSkill };
type MentionState = { start: number; caret: number; query: string; index: number } | null;

// 输入框 @ 引用候选：先按 @ 后的词过滤模板和技能，再拼成一张扁平菜单供键盘导航。
type RegionHint = { x: number; y: number; w: number; h: number };
type RegionRect = { x: number; y: number; w: number; h: number };

function detectMention(text: string, caret: number): { start: number; query: string } | null {
  const before = text.slice(0, caret);
  const match = before.match(/@([^\s@]{0,24})$/);
  if (!match) return null;
  return { start: caret - match[1].length - 1, query: match[1] };
}

function PaletteStrip({ palette }: { palette: Record<string, string> }) {
  const colors = [palette.background, palette.accent, palette.secondary, palette.surface, palette.ink];
  return <span className="palette-strip">{colors.filter(Boolean).map((color, index) => <i key={index} style={{ background: color }} />)}</span>;
}

function SkillPicker({ skills, value, onChange, disabled, autoLabel }: { skills: AgentSkill[]; value: string; onChange: (value: string) => void; disabled?: boolean; autoLabel: string }) {
  const [open, setOpen] = useState(false);
  const selected = skills.find((item) => item.name === value) ?? null;
  return (
    <div className="skill-picker-menu">
      <button type="button" className="picker-button" disabled={disabled} onClick={() => setOpen((current) => !current)} aria-expanded={open} title={value === 'auto' ? autoLabel : selected?.description ?? value}>
        <span>◇ 技能</span>
        <strong>{value === 'auto' ? autoLabel : selected?.description?.slice(0, 14) ?? value}</strong>
        <span className="picker-caret">⌄</span>
      </button>
      {open && <>
        <div className="picker-backdrop" onClick={() => setOpen(false)} />
        <div className="picker-pop" role="listbox" aria-label="选择技能">
          <button type="button" role="option" aria-selected={value === 'auto'} className={value === 'auto' ? 'active' : ''} onClick={() => { onChange('auto'); setOpen(false); }}>
            <strong>自动选择</strong>
            <small>由 Agent 根据本次需求自动匹配技能</small>
          </button>
          {skills.map((skill) => (
            <button type="button" key={skill.id} role="option" aria-selected={value === skill.name} className={value === skill.name ? 'active' : ''} onClick={() => { onChange(skill.name); setOpen(false); }}>
              <strong>{skill.description || skill.name}</strong>
              <small>{skill.name}{skill.when_to_use ? ` · ${skill.when_to_use}` : ''}</small>
            </button>
          ))}
        </div>
      </>}
    </div>
  );
}

function MentionMenu({ items, activeIndex, onPick }: { items: MentionItem[]; activeIndex: number; onPick: (item: MentionItem) => void }) {
  if (items.length === 0) return null;
  let previousKind = '';
  return (
    <div className="mention-menu" role="listbox" aria-label="@引用候选">
      {items.map((item, index) => {
        const groupLabel = item.kind === 'template' ? '模板' : '技能';
        const showGroup = item.kind !== previousKind;
        previousKind = item.kind;
        return (
          <div key={`${item.kind}-${item.label}`}>
            {showGroup && <div className="mention-group">{groupLabel}</div>}
            <button
              type="button"
              role="option"
              aria-selected={activeIndex === index}
              className={`mention-item ${activeIndex === index ? 'active' : ''}`}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => onPick(item)}
            >
              {item.kind === 'template' && item.template
                ? <>
                  <PaletteStrip palette={item.template.palette} />
                  <span className="mention-text"><strong>{item.template.name}</strong><small>{item.template.description}</small></span>
                </>
                : <span className="mention-text"><strong>{item.skill?.description || item.label}</strong><small>{item.skill?.when_to_use || item.label}</small></span>}
            </button>
          </div>
        );
      })}
    </div>
  );
}

const AGENT_ROLE_LABELS: Record<string, string> = {
  vision_intake: '图片理解 Agent',
  supervisor: '任务编排 Agent',
  planner: '方案策划 Agent',
  slide_writer: '页面撰写 Agent',
  visual_director: '视觉设计 Agent',
  reviewer: '内容审校 Agent',
};

const PROVIDER_PRESETS: Record<string, { label: string; base_url: string; model: string }> = {
  deepseek: { label: 'DeepSeek', base_url: 'https://api.deepseek.com', model: 'deepseek-chat' },
  minimax: { label: 'MiniMax', base_url: 'https://api.minimax.cn/v1', model: 'MiniMax-M3.1-Flash' },
  zhipu: { label: '智谱 GLM', base_url: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4-flash' },
  moonshot: { label: 'Kimi', base_url: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-8k' },
  qwen: { label: '通义千问', base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus' },
  custom: { label: '自定义', base_url: '', model: '' },
};

type ProviderDraft = { display_name?: string; base_url?: string; api_key?: string; model?: string; enabled?: boolean };

function ModelSettingsModal({ onClose }: { onClose: () => void }) {
  const [providers, setProviders] = useState<ModelProviderInfo[]>([]);
  const [drafts, setDrafts] = useState<Record<string, ProviderDraft>>({});
  const [testResults, setTestResults] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState('');
  const [notice, setNotice] = useState('');

  function refresh() {
    void listModelProviders()
      .then((rows) => {
        setProviders(rows);
        setDrafts({});
      })
      .catch((error) => setNotice(error instanceof Error ? error.message : '加载失败'));
  }

  useEffect(() => {
    refresh();
  }, []);

  function draftOf(row: ModelProviderInfo): ProviderDraft {
    return drafts[row.id] ?? {};
  }

  function setDraft(id: string, patch: ProviderDraft) {
    setDrafts((current) => ({ ...current, [id]: { ...current[id], ...patch } }));
  }

  async function saveRow(row: ModelProviderInfo): Promise<boolean> {
    const draft = draftOf(row);
    const apiKey = draft.api_key?.trim();
    setBusyId(row.id);
    setNotice('');
    try {
      const updated = await updateModelProvider(row.id, {
        display_name: draft.display_name?.trim() || row.display_name,
        base_url: draft.base_url?.trim() ?? row.base_url,
        model: draft.model?.trim() ?? row.model,
        enabled: draft.enabled ?? row.enabled,
        // Key 输入留空表示保留已存的 Key；只有真的输入了新值才提交。
        ...(apiKey ? { api_key: apiKey } : {}),
      });
      setProviders((rows) => rows.map((item) => (item.id === updated.id ? updated : item)));
      setDrafts((current) => ({ ...current, [row.id]: {} }));
      setNotice(`「${updated.display_name}」已保存`);
      return true;
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '保存失败');
      return false;
    } finally {
      setBusyId('');
    }
  }

  async function testRow(row: ModelProviderInfo) {
    if (!(await saveRow(row))) return;
    setBusyId(row.id);
    setTestResults((current) => ({ ...current, [row.id]: '测试中…' }));
    try {
      const result = await testModelProvider(row.id);
      setTestResults((current) => ({
        ...current,
        [row.id]: result.ok ? `✓ 连接成功（${result.latency_ms}ms）${result.reply ? `：${result.reply}` : ''}` : `✗ ${result.error ?? '失败'}`,
      }));
    } catch (error) {
      setTestResults((current) => ({ ...current, [row.id]: `✗ ${error instanceof Error ? error.message : '测试失败'}` }));
    } finally {
      setBusyId('');
    }
  }

  async function activate(row: ModelProviderInfo) {
    if (!(await saveRow(row))) return;
    setBusyId(row.id);
    try {
      await updateModelProvider(row.id, { is_active: true, enabled: true });
      setNotice(`已切换到「${row.display_name}」，之后的生成将使用这个模型`);
      refresh();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '切换失败');
    } finally {
      setBusyId('');
    }
  }

  function applyPreset(id: string, presetName: string) {
    const preset = PROVIDER_PRESETS[presetName];
    if (preset) setDraft(id, { base_url: preset.base_url, model: preset.model });
  }

  return (
    <div className="versions-overlay" role="dialog" aria-modal="true" aria-label="模型设置" onClick={onClose}>
      <div className="versions-panel model-panel" onClick={(event) => event.stopPropagation()}>
        <div className="versions-head"><strong>模型设置</strong><button type="button" onClick={onClose} aria-label="关闭">×</button></div>
        <p className="muted-copy">填写任意 OpenAI 兼容服务的 API Key，点「设为当前使用」立即生效（优先于 .env 配置）。Key 只显示尾号。</p>
        <div className="model-list">
          {providers.map((row) => {
            const draft = draftOf(row);
            const active = draft.enabled ?? row.enabled;
            return (
              <div key={row.id} className={`model-row ${row.is_active ? 'is-active' : ''}`}>
                <div className="model-row-head">
                  <label className="model-name"><input type="radio" checked={row.is_active} onChange={() => void activate(row)} title="设为当前使用" />{PROVIDER_PRESETS[row.name]?.label ?? row.display_name}{row.is_active && <span className="active-badge">使用中</span>}</label>
                  <label className="model-enabled"><input type="checkbox" checked={active} onChange={(event) => setDraft(row.id, { enabled: event.target.checked })} />启用</label>
                </div>
                <div className="model-fields">
                  <label>显示名<input value={draft.display_name ?? row.display_name} onChange={(event) => setDraft(row.id, { display_name: event.target.value })} /></label>
                  <label>Base URL<input value={draft.base_url ?? row.base_url} onChange={(event) => setDraft(row.id, { base_url: event.target.value })} placeholder="https://api.example.com/v1" /></label>
                  <label>API Key<input type="password" value={draft.api_key ?? ''} onChange={(event) => setDraft(row.id, { api_key: event.target.value })} placeholder={row.has_key ? `已配置 ${row.key_hint}` : '未配置'} autoComplete="new-password" /></label>
                  <label>模型<input value={draft.model ?? row.model} onChange={(event) => setDraft(row.id, { model: event.target.value })} placeholder="例如 deepseek-chat" /></label>
                </div>
                {row.name in PROVIDER_PRESETS && (
                  <div className="model-quick"><span>预设：</span>{Object.entries(PROVIDER_PRESETS).map(([key, preset]) => (
                    <button type="button" key={key} onClick={() => applyPreset(row.id, key)}>{preset.label}</button>
                  ))}</div>
                )}
                <div className="model-actions">
                  <button type="button" className="model-primary" disabled={busyId === row.id} onClick={() => void saveRow(row)}>保存</button>
                  <button type="button" disabled={busyId === row.id} onClick={() => void testRow(row)}>测试连接</button>
                  {row.is_active
                    ? <span className="active-hint">当前生成使用此模型</span>
                    : <button type="button" className="model-activate" disabled={busyId === row.id} onClick={() => void activate(row)}>设为当前使用</button>}
                </div>
                {testResults[row.id] && <div className={`model-test-result ${testResults[row.id].startsWith('✓') ? 'ok' : 'fail'}`}>{testResults[row.id]}</div>}
              </div>
            );
          })}
        </div>
        {notice && <div className="model-notice">{notice}</div>}
      </div>
    </div>
  );
}

function elapsedLabel(milliseconds: number): string {
  return milliseconds < 1000 ? `${Math.max(0.1, milliseconds / 1000).toFixed(1)} 秒` : `${(milliseconds / 1000).toFixed(1)} 秒`;
}

function AgentThinkingCard({
  busy,
  connection,
  activity,
  elapsedMs,
  trace,
  variant = 'panel',
}: {
  busy: boolean;
  connection: AgentStreamStatus['state'];
  activity: string;
  elapsedMs: number;
  trace: AgentTrace[];
  variant?: 'creation' | 'panel';
}) {
  const [expanded, setExpanded] = useState(busy);
  useEffect(() => {
    setExpanded(busy);
  }, [busy]);

  if (!busy && trace.length === 0) return null;

  return (
    <div className={`thinking-card ${variant === 'creation' ? 'is-creation' : ''} ${busy ? 'is-busy' : 'is-done'}`} aria-live="polite">
      <button type="button" className="thinking-head" onClick={() => setExpanded((v) => !v)} aria-expanded={expanded}>
        <span className={`thinking-dot ${busy ? 'is-pulsing' : 'is-done'} ${connection}`} />
        <span className="thinking-title">
          <strong>{busy ? 'AI 思考与执行中' : 'AI 思考过程已完成'}</strong>
          <small>{busy ? activity : `共 ${trace.length} 个步骤`}</small>
        </span>
        <span className="thinking-time">{busy ? '用时' : '共用时'} {elapsedLabel(elapsedMs)}</span>
        <span className={`thinking-chevron ${expanded ? 'open' : ''}`}>⌄</span>
      </button>
      {expanded && (
        <div className="thinking-steps">
          {trace.map((entry, index) => {
            const isLatestActive = busy && index === trace.length - 1 && entry.tone !== 'success';
            return (
              <div className={`thinking-step ${entry.tone ?? ''} ${isLatestActive ? 'is-active' : ''}`} key={`${entry.label}-${entry.detail}-${index}`}>
                <span className="thinking-step-icon">{entry.tone === 'success' ? '✓' : entry.tone === 'warning' ? '!' : isLatestActive ? '◌' : '•'}</span>
                <strong className="thinking-step-label">{entry.label}</strong>
                <span className="thinking-step-detail">{entry.detail}</span>
                {entry.elapsedMs !== undefined && <small className="thinking-step-ms">{elapsedLabel(entry.elapsedMs)}</small>}
              </div>
            );
          })}
          {busy && trace.length === 0 && (
            <div className="thinking-step is-active">
              <span className="thinking-step-icon">◌</span>
              <strong className="thinking-step-label">初始化</strong>
              <span className="thinking-step-detail">{activity}</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function AgentPlanCard({ plan, status, busy, onConfirm }: { plan: AgentPlan; status: 'pending' | 'generating'; busy: boolean; onConfirm: () => void }) {
  return (
    <div className="agent-plan-card">
      <div className="agent-plan-head">
        <div><span className="eyebrow">PROPOSED PLAN</span><strong>{plan.title || '演示文稿方案'}</strong></div>
        <span className="agent-plan-count">{plan.slides.length} 页</span>
      </div>
      <ol className="agent-plan-list">
        {plan.slides.map((item, index) => (
          <li key={`${item.title ?? 'slide'}-${index}`}>
            <span className="plan-index">{String(index + 1).padStart(2, '0')}</span>
            <div>
              <strong>{item.title || `第 ${index + 1} 页`}</strong>
              {item.subtitle && <span className="plan-subtitle">{item.subtitle}</span>}
              {item.bullets && item.bullets.length > 0 && <span className="plan-bullets">{item.bullets.slice(0, 4).join(' · ')}</span>}
            </div>
          </li>
        ))}
      </ol>
      <div className="agent-plan-actions">
        <button type="button" onClick={onConfirm} disabled={busy || status === 'generating'}>{status === 'generating' ? '正在生成 PPT…' : '确认并生成 PPT'}</button>
        <span>不满意可以直接在下方继续描述修改，会重新生成方案。</span>
      </div>
    </div>
  );
}

function makeStarterDeck(): DeckIR {
  return {
    deck_id: `deck-${Date.now()}`,
    title: 'Untitled presentation',
    version: 1,
    slides: [
      {
        id: 'slide-1',
        width: 13.333,
        height: 7.5,
        background: { color: '#F8FAFC' },
        elements: [
          {
            type: 'text',
            id: 'title',
            frame: { x: 1.05, y: 1.2, w: 8.7, h: 0.78 },
            text: '从想法到一页好 PPT',
            style: { font_size: 28, bold: true, color: '#111827', font_family: 'Aptos Display' },
            z_index: 2,
          },
          {
            type: 'text',
            id: 'subtitle',
            frame: { x: 1.08, y: 2.2, w: 7.8, h: 0.55 },
            text: '在画布中编辑内容，再交给 Agent 生成演示文稿',
            style: { font_size: 14, color: '#64748B' },
            z_index: 2,
          },
          {
            type: 'shape',
            id: 'accent',
            shape: 'roundRect',
            frame: { x: 1.08, y: 3.5, w: 3.9, h: 1.6 },
            fill: { color: '#DBEAFE' },
            stroke: { color: '#93C5FD', width: 1 },
            z_index: 1,
          },
        ],
        notes: 'Starter slide created by Deckly.',
      },
    ],
    theme: { primary: '#4F46E5', ink: '#111827' },
  };
}

function makeBlankDeck(): DeckIR {
  const starter = makeStarterDeck();
  return {
    ...starter,
    deck_id: `deck-${Date.now()}`,
    slides: [
      {
        id: 'slide-1',
        width: 13.333,
        height: 7.5,
        background: { color: '#FFFFFF' },
        elements: [],
        notes: 'Blank canvas ready for Agent.',
      },
    ],
  };
}

function makeLocalAgentElements(prompt: string): SlideElement[] {
  const idBase = `agent-${Date.now()}`;
  const title = prompt.length > 32 ? `${prompt.slice(0, 32)}…` : prompt;
  return [
    {
      type: 'text',
      id: `${idBase}-title`,
      frame: { x: 1.05, y: 1.05, w: 10.6, h: 0.82 },
      text: title || 'Agent 生成的演示文稿',
      style: { font_size: 28, bold: true, color: '#111827', font_family: 'Aptos Display' },
      z_index: 3,
    },
    {
      type: 'text',
      id: `${idBase}-body`,
      frame: { x: 1.08, y: 2.15, w: 9.3, h: 0.8 },
      text: 'Agent 已将这页内容渲染到画布，你可以继续拖动、编辑和调整。',
      style: { font_size: 15, color: '#64748B' },
      z_index: 3,
    },
    {
      type: 'shape',
      id: `${idBase}-accent`,
      shape: 'roundRect',
      frame: { x: 1.08, y: 3.35, w: 4.35, h: 1.75 },
      fill: { color: '#DBEAFE' },
      stroke: { color: '#93C5FD', width: 1 },
      z_index: 1,
    },
  ];
}

function loadDeck(): DeckIR {
  try {
    const stored = window.localStorage.getItem(DECK_STORAGE_KEY);
    if (stored) {
      const parsed = JSON.parse(stored) as DeckIR;
      if (parsed?.slides?.length) return parsed;
    }
  } catch {
    // Ignore malformed or unavailable browser storage and use a fresh deck.
  }
  return makeBlankDeck();
}

function loadHistory(): HistoryEntry[] {
  try {
    const stored = window.localStorage.getItem(HISTORY_STORAGE_KEY);
    const parsed = stored ? JSON.parse(stored) as HistoryEntry[] : [];
    return Array.isArray(parsed) ? parsed.slice(0, 12) : [];
  } catch {
    return [];
  }
}

function upsertHistory(items: HistoryEntry[], entry: HistoryEntry): HistoryEntry[] {
  return [
    entry,
    ...items.filter((item) => item.id !== entry.id && (!entry.serverDeckId || item.serverDeckId !== entry.serverDeckId)),
  ].slice(0, 12);
}

function deckHasElements(deck: DeckIR): boolean {
  return deck.slides.some((item) => item.elements.length > 0 || Boolean(item.background.image));
}

function isHighFidelityDeck(deck: DeckIR): boolean {
  return deck.metadata?.delivery_mode === 'high_fidelity';
}

function localProjectId(): string {
  const existing = window.localStorage.getItem(PROJECT_STORAGE_KEY);
  if (existing?.startsWith('local-')) return existing;
  const id = `local-${Date.now().toString(36)}`;
  window.localStorage.setItem(PROJECT_STORAGE_KEY, id);
  return id;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

// localStorage 容量有限：插入画布的图片先按最大边长缩放，再以内联 data URL 保存。
function readImageFile(file: File, maxDimension: number): Promise<ImageAsset> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('图片读取失败'));
    reader.onload = () => {
      const src = typeof reader.result === 'string' ? reader.result : '';
      if (!src) {
        reject(new Error('图片读取失败'));
        return;
      }
      const image = new Image();
      image.onerror = () => reject(new Error('图片格式不支持'));
      image.onload = () => {
        const scale = Math.min(1, maxDimension / Math.max(image.width, image.height));
        if (scale >= 1 && file.size <= MAX_STORED_IMAGE_BYTES) {
          resolve({ src, width: image.width, height: image.height });
          return;
        }
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(image.width * scale));
        canvas.height = Math.max(1, Math.round(image.height * scale));
        const context = canvas.getContext('2d');
        if (!context) {
          resolve({ src, width: image.width, height: image.height });
          return;
        }
        context.drawImage(image, 0, 0, canvas.width, canvas.height);
        const keepAlpha = ['image/png', 'image/webp', 'image/svg+xml'].includes(file.type);
        resolve({ src: canvas.toDataURL(keepAlpha ? 'image/png' : 'image/jpeg', 0.85), width: canvas.width, height: canvas.height });
      };
      image.src = src;
    };
    reader.readAsDataURL(file);
  });
}

function backgroundStyle(background: SlideIR['background']): CSSProperties {
  const style: CSSProperties = { backgroundColor: background.color };
  if (background.image) {
    style.backgroundImage = `url("${background.image}")`;
    style.backgroundSize = background.fit === 'cover' ? 'cover' : background.fit === 'stretch' ? '100% 100%' : 'contain';
    style.backgroundPosition = 'center';
    style.backgroundRepeat = 'no-repeat';
  }
  return style;
}

function formatStep(job: Job | null): string {
  if (!job) return '未生成';
  const labels: Record<string, string> = {
    queued: '排队中',
    validating: '检查内容',
    rendering: '渲染 PPT',
    completed: '已完成',
    failed: '失败',
  };
  return labels[job.status] ?? job.current_step ?? job.status;
}

function elementStyle(element: SlideElement, slide: SlideIR): CSSProperties {
  const frame = element.frame;
  const transforms: string[] = [];
  if ('flipX' in element && element.flipX) transforms.push('scaleX(-1)');
  if ('flipY' in element && element.flipY) transforms.push('scaleY(-1)');
  if ('rotation' in element && element.rotation) transforms.push(`rotate(${element.rotation}deg)`);
  return {
    left: `${(frame.x / slide.width) * 100}%`,
    top: `${(frame.y / slide.height) * 100}%`,
    width: `${(frame.w / slide.width) * 100}%`,
    height: `${(frame.h / slide.height) * 100}%`,
    zIndex: element.z_index ?? 0,
    transform: transforms.length ? transforms.join(' ') : undefined,
    transformOrigin: 'center center',
  };
}

type RenderElementOptions = {
  entranceDelay?: number;
  selected?: boolean;
  interactive?: boolean;
  onPointerDown?: (event: PointerEvent<HTMLDivElement>, element: SlideElement) => void;
};

function renderElement(element: SlideElement, slide: SlideIR, options: RenderElementOptions = {}) {
  const { entranceDelay, selected = false, interactive = false, onPointerDown } = options;
  const baseStyle = elementStyle(element, slide);
  const entranceClass = entranceDelay !== undefined ? ' present-entrance' : '';
  const entranceStyle = entranceDelay !== undefined ? { animationDelay: `${entranceDelay}ms` } : undefined;
  const className = `canvas-element${selected ? ' is-selected' : ''}${interactive ? ' is-editable' : ''}`;
  const interactionProps = interactive && onPointerDown
    ? { onPointerDown: (event: PointerEvent<HTMLDivElement>) => onPointerDown(event, element) }
    : {};
  if (element.type === 'text') {
    const style = element.style ?? {};
    return (
      <div
        key={element.id}
        className={`${className} text-element${entranceClass}`}
        style={{ ...baseStyle, ...entranceStyle, color: style.color ?? '#111827', textAlign: style.align ?? 'left', fontWeight: style.bold ? 700 : 400, fontStyle: style.italic ? 'italic' : 'normal', fontSize: `${Math.max(11, (style.font_size ?? 24) * 0.66)}px`, fontFamily: style.font_family ?? 'Aptos' }}
        {...interactionProps}
      >
        {element.text}
      </div>
    );
  }
  if (element.type === 'shape') {
    const fill = element.fill;
    const stroke = element.stroke;
    const shapeStyle: CSSProperties = {
      ...baseStyle,
      background: element.shape === 'line' ? 'transparent' : fill?.color ?? '#E2E8F0',
      opacity: fill ? 1 - (fill.transparency ?? 0) / 100 : 1,
      border: stroke ? `${Math.max(1, stroke.width ?? 1)}px solid ${stroke.color}` : 'none',
      borderRadius: element.shape === 'ellipse' ? '50%' : element.shape === 'roundRect' ? '16px' : '4px',
    };
    if (element.shape === 'line') shapeStyle.borderTop = `${Math.max(1, stroke?.width ?? 2)}px solid ${stroke?.color ?? '#94A3B8'}`;
    return <div key={element.id} className={`${className} shape-element${entranceClass}`} style={{ ...shapeStyle, ...entranceStyle }} {...interactionProps} />;
  }
  return (
    <div key={element.id} className={`${className} image-element${entranceClass}`} style={{ ...baseStyle, ...entranceStyle }} {...interactionProps}>
      <img src={element.src} alt="" draggable={false} style={{ objectFit: element.fit === 'stretch' ? 'fill' : element.fit ?? 'contain' }} />
    </div>
  );
}

function RichSlideFrame({ html }: { html: string }) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(0.648);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const update = () => {
      const w = el.clientWidth;
      if (w > 0) setScale(w / 1280);
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  return (
    <div ref={wrapRef} className="rich-slide-wrap">
      <iframe
        className="rich-slide-iframe"
        srcDoc={html}
        sandbox=""
        title="Rich slide preview"
        style={{ transform: `scale(${scale})`, pointerEvents: 'none' }}
      />
    </div>
  );
}

type WatermarkPosition = 'top-right' | 'bottom-left' | 'center';
type WatermarkConfig = { enabled: boolean; src: string; position: WatermarkPosition; opacity: number; auto_invert?: boolean };
const DEFAULT_SCHOOL_LOGO_URL = `${((import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, '') ?? '')}/api/v1/assets/school-logo`;

function isDarkHex(color?: string): boolean {
  if (!color) return false;
  let v = color.replace('#', '');
  if (v.length === 3) v = v.split('').map((c) => c + c).join('');
  if (v.length !== 6) return false;
  const r = parseInt(v.slice(0, 2), 16);
  const g = parseInt(v.slice(2, 4), 16);
  const b = parseInt(v.slice(4, 6), 16);
  return 0.299 * r + 0.587 * g + 0.114 * b < 130;
}

function getDeckWatermark(deck: DeckIR): WatermarkConfig | null {
  const raw = deck.metadata?.watermark as Partial<WatermarkConfig> | undefined;
  if (!raw || !raw.enabled || !raw.src) return null;
  return {
    enabled: true,
    src: String(raw.src),
    position: (raw.position === 'bottom-left' || raw.position === 'center' ? raw.position : 'top-right'),
    opacity: typeof raw.opacity === 'number' ? raw.opacity : (raw.position === 'center' ? 0.14 : 0.88),
    auto_invert: raw.auto_invert !== false,
  };
}

function WatermarkOverlay({ watermark, bgColor }: { watermark: WatermarkConfig | null; bgColor?: string }) {
  if (!watermark) return null;
  const inverted = watermark.auto_invert !== false && isDarkHex(bgColor);
  return (
    <div
      className={`watermark-overlay pos-${watermark.position} ${inverted ? 'is-inverted' : ''}`}
      style={{ opacity: watermark.opacity }}
    >
      <img src={watermark.src} alt="" draggable={false} />
    </div>
  );
}

function slideRichHtml(slide: SlideIR | undefined): string | null {
  const value = slide?.metadata?.rich_html;
  return typeof value === 'string' && value.trim().length > 0 ? value : null;
}

function NumberField({ label, value, onChange }: { label: string; value: number; onChange: (value: number) => void }) {
  return (
    <label className="field compact-field">
      <span>{label}</span>
      <input type="number" step="0.1" value={Number(value.toFixed(2))} onChange={(event) => onChange(Number(event.target.value))} />
    </label>
  );
}

function App() {
  const [deck, setDeck] = useState<DeckIR>(() => loadDeck());
  const [workspaceMode, setWorkspaceMode] = useState<'start' | 'editor'>(() => deckHasElements(loadDeck()) ? 'editor' : 'start');
  const [resourceSection, setResourceSection] = useState<ResourceSection | null>(null);
  const [projectId, setProjectId] = useState<string>(() => localProjectId());
  const [history, setHistory] = useState<HistoryEntry[]>(() => loadHistory());
  const [selectedSlideId, setSelectedSlideId] = useState('slide-1');
  const [selectedElementId, setSelectedElementId] = useState<string | null>(null);
  const [canvasMode, setCanvasMode] = useState<CanvasMode>(() => loadDeck().slides.some((item) => Boolean(slideRichHtml(item))) ? 'preview' : 'edit');
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const [presenting, setPresenting] = useState(false);
  const [presentIndex, setPresentIndex] = useState(0);
  const [presentScale, setPresentScale] = useState(1);
  const [autoPlay, setAutoPlay] = useState(false);
  const [autoPlaySeconds, setAutoPlaySeconds] = useState(5);
  const [bgmName, setBgmName] = useState('');
  const [bgmPlaying, setBgmPlaying] = useState(false);
  const [zoom, setZoom] = useState(72);
  const [agentPrompt, setAgentPrompt] = useState('');
  const [agentAttachments, setAgentAttachments] = useState<AgentAttachment[]>([]);
  const [agentScope, setAgentScope] = useState<AgentScope>('deck');
  const [availableSkills, setAvailableSkills] = useState<AgentSkill[]>([]);
  const [templates, setTemplates] = useState<StyleTemplate[]>([]);
  const [selectedSkillName, setSelectedSkillName] = useState('auto');
  const [selectedTemplate, setSelectedTemplate] = useState<string | null>(null);
  const [mention, setMention] = useState<MentionState>(null);
  const [agentMessages, setAgentMessages] = useState<AgentMessage[]>([
    { role: 'agent', text: '你好，我是你的 PPT Agent。告诉我想修改哪一页或哪个元素。' },
  ]);
  const [agentBusy, setAgentBusy] = useState(false);
  const [agentElapsedMs, setAgentElapsedMs] = useState(0);
  const [agentConnection, setAgentConnection] = useState<AgentStreamStatus['state']>('disconnected');
  const [agentActivity, setAgentActivity] = useState('等待任务');
  const [agentTrace, setAgentTrace] = useState<AgentTrace[]>([]);
  const [streamingReply, setStreamingReply] = useState<string | null>(null);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const [versions, setVersions] = useState<DeckVersionInfo[]>([]);
  const [modelSettingsOpen, setModelSettingsOpen] = useState(false);
  const [watermarkMenuOpen, setWatermarkMenuOpen] = useState(false);
  const watermarkInputRef = useRef<HTMLInputElement>(null);
  const [bgMenuOpen, setBgMenuOpen] = useState(false);
  const bgImageInputRef = useRef<HTMLInputElement>(null);
  const [selectMode, setSelectMode] = useState(false);
  const [regionRect, setRegionRect] = useState<RegionRect | null>(null);
  const [regionHint, setRegionHint] = useState<RegionHint | null>(null);
  const [pendingPlan, setPendingPlan] = useState<PendingPlan | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [generating, setGenerating] = useState(false);
  const [message, setMessage] = useState('本地编辑模式 · 自动保存');
  const agentRunRef = useRef(0);
  const agentStartedAtRef = useRef<number | null>(null);
  const agentTaskStartedAtRef = useRef<Record<string, number>>({});
  const stageRef = useRef<HTMLDivElement>(null);
  const imageInputRef = useRef<HTMLInputElement>(null);
  const replaceImageTargetRef = useRef<string | null>(null);
  const dragRef = useRef<{ id: string; startX: number; startY: number; frame: Frame } | null>(null);
  const editDirtyRef = useRef(false);
  const forcedPreviewRef = useRef(false);
  const agentAttachmentInputRef = useRef<HTMLInputElement>(null);
  const composerTextareaRef = useRef<HTMLTextAreaElement>(null);
  const regionStartRef = useRef<{ x: number; y: number } | null>(null);
  const bgmAudioRef = useRef<HTMLAudioElement | null>(null);
  const bgmInputRef = useRef<HTMLInputElement>(null);
  const serverDeckIdRef = useRef<string | null>(window.localStorage.getItem(ACTIVE_SERVER_DECK_STORAGE_KEY));
  const agentSessionIdRef = useRef<string | null>(window.localStorage.getItem(ACTIVE_AGENT_SESSION_STORAGE_KEY));
  const historyEntryIdRef = useRef(window.localStorage.getItem(ACTIVE_HISTORY_ENTRY_STORAGE_KEY) ?? deck.deck_id);

  useEffect(() => {
    let cancelled = false;
    void Promise.all([listSkills(), listTemplates().catch(() => [])])
      .then(([skills, templateRows]) => {
        if (cancelled) return;
        setAvailableSkills(skills.filter((skill) => {
          const metadata = skill.input_schema_json?.['x-skill'] as Record<string, unknown> | undefined;
          return skill.enabled && metadata?.user_invocable !== false;
        }));
        setTemplates(templateRows);
      })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem(DECK_STORAGE_KEY, JSON.stringify(deck));
    } catch {
      setMessage('本地存储空间不足 · 图片可能无法持久保存');
    }
  }, [deck]);

  useEffect(() => {
    // 历史列表写入 localStorage 时剥离体积较大的 rich_html，避免超出 5MB 配额导致历史保存失败；
    // 切换历史时会自动从后端 getDeck 拉取完整数据。
    const compactHistory = history.slice(0, 12).map((entry) => ({
      ...entry,
      deck: {
        ...entry.deck,
        slides: entry.deck.slides.map((s) => {
          if (!s.metadata?.rich_html) return s;
          const { rich_html: _drop, ...restMeta } = s.metadata;
          return { ...s, metadata: restMeta };
        }),
      },
    }));
    for (let count = compactHistory.length; count >= 1; count -= 1) {
      try {
        window.localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(compactHistory.slice(0, count)));
        return;
      } catch {
        // Retry with fewer snapshots instead of losing the complete history write.
      }
    }
  }, [history]);

  useEffect(() => {
    const serverProjectId = window.localStorage.getItem(SERVER_PROJECT_STORAGE_KEY);
    if (!serverProjectId) return;
    let cancelled = false;
    void getProjectHistory(serverProjectId)
      .then((decks) => {
        if (cancelled) return;
        setProjectId(serverProjectId);
        setHistory((items) => decks.reduce((merged, item) => {
          const existing = merged.find((entry) => entry.serverDeckId === item.id || entry.deck.deck_id === item.id);
          const entry: HistoryEntry = {
            id: existing?.id ?? `server-${item.id}`,
            title: item.title || '未命名演示文稿',
            deck: existing?.deck ?? item.ir,
            savedAt: existing?.savedAt ?? item.created_at ?? new Date().toISOString(),
            messages: existing?.messages,
            serverDeckId: item.id,
            serverProjectId,
            agentSessionId: existing?.agentSessionId,
          };
          return upsertHistory(merged, entry);
        }, items));
      })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    const hasConversation = agentMessages.some((item) => item.role === 'user');
    if (!deckHasElements(deck) && !hasConversation) return;
    const timer = window.setTimeout(() => {
      const entry: HistoryEntry = {
        id: historyEntryIdRef.current,
        title: deck.title || '未命名演示文稿',
        deck,
        savedAt: new Date().toISOString(),
        messages: agentMessages,
        serverDeckId: serverDeckIdRef.current ?? undefined,
        serverProjectId: window.localStorage.getItem(SERVER_PROJECT_STORAGE_KEY) ?? undefined,
        agentSessionId: agentSessionIdRef.current ?? undefined,
      };
      setHistory((items) => upsertHistory(items, entry));
    }, 250);
    return () => window.clearTimeout(timer);
  }, [deck, agentMessages]);

  const slide = useMemo(() => deck.slides.find((item) => item.id === selectedSlideId) ?? deck.slides[0], [deck.slides, selectedSlideId]);
  const presentationSlide = deck.slides[presentIndex] ?? deck.slides[0];
  const highFidelityMode = isHighFidelityDeck(deck);
  const deckWatermark = useMemo(() => getDeckWatermark(deck), [deck]);
  const currentRichHtml = slideRichHtml(slide);
  const deckHasRichHtml = useMemo(() => deck.slides.some((item) => Boolean(slideRichHtml(item))), [deck.slides]);
  // 高保真 Deck 由 PPTAgent 真实排版，元素与版面强绑定，强制只读以免手动微调破坏还原度。
  const canEdit = !highFidelityMode;
  const editing = canvasMode === 'edit' && canEdit;
  const selectedElement = editing ? slide?.elements.find((item) => item.id === selectedElementId) ?? null : null;

  useEffect(() => {
    if (highFidelityMode) {
      // 高保真 Deck 强制只读；切回普通 Deck 时自动恢复可编辑，但不覆盖用户手动选择的只读。
      forcedPreviewRef.current = true;
      setCanvasMode('preview');
    } else if (forcedPreviewRef.current) {
      forcedPreviewRef.current = false;
      setCanvasMode(deckHasRichHtml ? 'preview' : 'edit');
    }
  }, [highFidelityMode, deckHasRichHtml]);

  useEffect(() => {
    setSelectedElementId(null);
  }, [selectedSlideId]);

  // 元素编辑后防抖同步到服务器；没有服务端 Deck 时只留在本地历史。
  useEffect(() => {
    if (!editDirtyRef.current) return;
    const timer = window.setTimeout(() => {
      editDirtyRef.current = false;
      const serverDeckId = serverDeckIdRef.current;
      if (!serverDeckId) {
        setMessage('已保存到本地 · 连接后端后自动同步');
        return;
      }
      void updateDeck(serverDeckId, { title: deck.title, ir: deck })
        .then(() => setMessage('已自动保存到服务器'))
        .catch(() => setMessage('已保存到本地 · 服务器暂不可用'));
    }, 700);
    return () => window.clearTimeout(timer);
  }, [deck]);

  useEffect(() => {
    function handleEditorKey(event: KeyboardEvent) {
      if (presenting || !editing) return;
      const target = event.target;
      if (target instanceof HTMLElement && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable || target.closest('button, a'))) return;
      if (event.key === 'Escape') {
        setSelectedElementId(null);
        return;
      }
      if ((event.key === 'Delete' || event.key === 'Backspace') && selectedElementId) {
        event.preventDefault();
        deleteElement(selectedElementId);
      }
    }
    window.addEventListener('keydown', handleEditorKey);
    return () => window.removeEventListener('keydown', handleEditorKey);
  }, [presenting, editing, selectedElementId]);
  const selectedTemplateMeta = templates.find((item) => item.id === selectedTemplate) ?? null;
  // 文件没有获得服务端 attachment id 时，绝不能只把文件名发给 Agent：那会让用户以为图片已被理解，实际后端并没有图片字节。
  const anyAttachmentUploading = agentAttachments.some((item) => item.uploading);
  const agentSubmitDisabled = (!agentPrompt.trim() && agentAttachments.length === 0)
    || agentBusy
    || anyAttachmentUploading
    || agentAttachments.some((item) => !item.uploading && !item.id);

  const mentionItems = useMemo<MentionItem[]>(() => {
    if (!mention) return [];
    const query = mention.query.trim().toLowerCase();
    const matches = (text: string) => !query || text.toLowerCase().includes(query);
    const templateItems: MentionItem[] = templates
      .filter((item) => matches(`${item.name} ${item.description} ${item.id}`))
      .slice(0, 6)
      .map((item) => ({ kind: 'template', label: item.name, template: item }));
    const skillItems: MentionItem[] = availableSkills
      .filter((item) => matches(`${item.name} ${item.description} ${item.when_to_use ?? ''}`))
      .slice(0, 6)
      .map((item) => ({ kind: 'skill', label: item.name, skill: item }));
    return [...templateItems, ...skillItems];
  }, [mention, templates, availableSkills]);

  function appendTrace(entry: AgentTrace) {
    setAgentTrace((items) => [...items, entry].slice(-24));
  }

  function handleComposerChange(event: ChangeEvent<HTMLTextAreaElement>) {
    const text = event.target.value;
    setAgentPrompt(text);
    const caret = event.target.selectionStart ?? text.length;
    const detected = detectMention(text, caret);
    setMention(detected ? { ...detected, caret, index: 0 } : null);
  }

  function applyMention(item: MentionItem) {
    if (!mention) return;
    const before = agentPrompt.slice(0, mention.start);
    const after = agentPrompt.slice(mention.caret);
    const replacement = `@${item.label} `;
    setAgentPrompt(`${before}${replacement}${after}`);
    if (item.kind === 'template' && item.template) setSelectedTemplate(item.template.id);
    if (item.kind === 'skill') setSelectedSkillName(item.skill?.name ?? 'auto');
    setMention(null);
    const caret = before.length + replacement.length;
    window.setTimeout(() => composerTextareaRef.current?.setSelectionRange(caret, caret), 0);
  }

  function handleAgentComposerKeyDown(event: ReactKeyboardEvent<HTMLTextAreaElement>) {
    if (mention && mentionItems.length > 0) {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        const delta = event.key === 'ArrowDown' ? 1 : -1;
        setMention((current) => current
          ? { ...current, index: (current.index + delta + mentionItems.length) % mentionItems.length }
          : current);
        return;
      }
      if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
        event.preventDefault();
        applyMention(mentionItems[mention.index] ?? mentionItems[0]);
        return;
      }
      if (event.key === 'Escape') {
        event.preventDefault();
        setMention(null);
        return;
      }
    }
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    event.currentTarget.form?.requestSubmit();
  }

  useEffect(() => {
    if (!agentBusy || agentStartedAtRef.current === null) return;
    const updateElapsed = () => setAgentElapsedMs(Date.now() - (agentStartedAtRef.current ?? Date.now()));
    updateElapsed();
    const timer = window.setInterval(updateElapsed, 250);
    return () => window.clearInterval(timer);
  }, [agentBusy]);

  useEffect(() => {
    if (!presenting) return;
    function updateScale() {
      // 完整适配视口：按较小比例等比缩放，确保 16:9 幻灯片内容不被裁切。
      const scale = Math.min(
        window.innerWidth / PRESENT_BASE_WIDTH,
        window.innerHeight / PRESENT_BASE_HEIGHT,
      );
      setPresentScale(Math.max(0.2, scale));
    }
    updateScale();
    window.addEventListener('resize', updateScale);
    return () => window.removeEventListener('resize', updateScale);
  }, [presenting]);

  useEffect(() => {
    if (!presenting) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previousOverflow;
      bgmAudioRef.current?.pause();
      setBgmPlaying(false);
    };
  }, [presenting]);

  useEffect(() => {
    if (!presenting || !autoPlay || deck.slides.length === 0) return;
    const timer = window.setInterval(() => {
      setPresentIndex((index) => (index + 1) % deck.slides.length);
    }, Math.max(2, autoPlaySeconds) * 1000);
    return () => window.clearInterval(timer);
  }, [presenting, autoPlay, autoPlaySeconds, deck.slides.length]);

  function handleBgmFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    bgmAudioRef.current?.pause();
    const audio = new Audio(URL.createObjectURL(file));
    audio.loop = true;
    audio.volume = 0.6;
    bgmAudioRef.current = audio;
    setBgmName(file.name);
    void audio.play().then(() => setBgmPlaying(true)).catch(() => setBgmPlaying(false));
  }

  function toggleBgm() {
    const audio = bgmAudioRef.current;
    if (!audio) {
      bgmInputRef.current?.click();
      return;
    }
    if (audio.paused) {
      void audio.play().then(() => setBgmPlaying(true)).catch(() => undefined);
      setBgmPlaying(true);
    } else {
      audio.pause();
      setBgmPlaying(false);
    }
  }

  useEffect(() => {
    if (!presenting) return;
    function handlePresentationKey(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault();
        setPresenting(false);
        return;
      }
      if (event.key === 'ArrowRight' || event.key === 'ArrowDown' || event.key === 'PageDown' || event.key === ' ' || event.key === 'Enter') {
        event.preventDefault();
        setPresentIndex((index) => Math.min(index + 1, deck.slides.length - 1));
        return;
      }
      if (event.key === 'ArrowLeft' || event.key === 'ArrowUp' || event.key === 'PageUp') {
        event.preventDefault();
        setPresentIndex((index) => Math.max(index - 1, 0));
        return;
      }
      if (event.key === 'Home') {
        event.preventDefault();
        setPresentIndex(0);
      } else if (event.key === 'End') {
        event.preventDefault();
        setPresentIndex(deck.slides.length - 1);
      }
    }
    window.addEventListener('keydown', handlePresentationKey);
    return () => window.removeEventListener('keydown', handlePresentationKey);
  }, [presenting, deck.slides.length]);

  function updateDeckTitle(title: string) {
    markEdited();
    setDeck((current) => ({ ...current, title }));
  }

  function applyBackgroundToRichHtml(html: string, bg: { color?: string; image?: string | null }): string {
    const cleaned = html.replace(/<style id="deckly-bg-override">[\s\S]*?<\/style>/g, '');
    const bgCss = bg.image
      ? `url("${bg.image.replace(/"/g, '\\"')}") center / cover no-repeat`
      : (bg.color || '#FFFFFF');
    const override = `<style id="deckly-bg-override">html,body,.slide,.def-cover{background:${bgCss} !important;background-size:cover !important;background-position:center !important;}</style>`;
    return cleaned.includes('</head>') ? cleaned.replace('</head>', `${override}</head>`) : `${override}${cleaned}`;
  }

  function applySlideBackground(nextBg: { color: string; image?: string | null }, scope: 'slide' | 'all' = 'slide') {
    markEdited();
    setDeck((current) => ({
      ...current,
      slides: current.slides.map((item) => {
        if (scope === 'slide' && item.id !== slide.id) return item;
        const updatedBg = {
          ...item.background,
          color: nextBg.color,
          image: nextBg.image ?? undefined,
          fit: 'cover' as const,
        };
        const existingRich = typeof item.metadata?.rich_html === 'string' ? item.metadata.rich_html : '';
        const updatedMeta = existingRich
          ? { ...(item.metadata ?? {}), rich_html: applyBackgroundToRichHtml(existingRich, nextBg) }
          : item.metadata;
        return { ...item, background: updatedBg, metadata: updatedMeta };
      }),
    }));
    setMessage(scope === 'all' ? '已将新背景应用到全部页面（预览与导出同步生效）' : '已更新当前页背景（预览与导出同步生效）');
  }

  function handleBgImageFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file || !file.type.startsWith('image/')) return;
    void readImageFile(file, 1600).then((asset) => {
      applySlideBackground({ color: slide.background.color || '#FFFFFF', image: asset.src }, 'slide');
      setBgMenuOpen(false);
    }).catch((error) => setMessage(error instanceof Error ? error.message : '背景图片读取失败'));
  }

  function applyWatermark(next: WatermarkConfig | null) {
    markEdited();
    setDeck((current) => {
      const meta = { ...(current.metadata ?? {}) };
      if (next) meta.watermark = next;
      else delete meta.watermark;
      return { ...current, metadata: meta };
    });
    setMessage(next ? '已应用校徽/水印（预览、播放与导出 PPTX 同步生效）' : '已关闭水印');
  }

  function handleWatermarkFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file || !file.type.startsWith('image/')) return;
    void readImageFile(file, 900).then((asset) => {
      applyWatermark({
        enabled: true,
        src: asset.src,
        position: deckWatermark?.position ?? 'top-right',
        opacity: deckWatermark?.position === 'center' ? 0.14 : 0.88,
        auto_invert: true,
      });
      setWatermarkMenuOpen(false);
    }).catch((error) => setMessage(error instanceof Error ? error.message : '水印图片读取失败'));
  }

  function markEdited() {
    editDirtyRef.current = true;
  }

  function stripRichHtml(item: SlideIR): SlideIR {
    if (!item.metadata?.rich_html) return item;
    const { rich_html: _drop, ...rest } = item.metadata;
    return { ...item, metadata: rest };
  }

  function updateSlide(patch: Partial<SlideIR>) {
    markEdited();
    setDeck((current) => ({ ...current, slides: current.slides.map((item) => item.id === slide.id ? stripRichHtml({ ...item, ...patch }) : item) }));
  }

  function updateElement(id: string, updater: (element: SlideElement) => SlideElement) {
    markEdited();
    setDeck((current) => ({ ...current, slides: current.slides.map((item) => item.id === slide.id ? stripRichHtml({ ...item, elements: item.elements.map((element) => element.id === id ? updater(element) : element) }) : item) }));
  }

  function addText() {
    if (!editing) return;
    const element: TextElement = { type: 'text', id: `text-${Date.now()}`, frame: { x: 1.2, y: 3, w: 5.5, h: 0.7 }, text: '双击右侧输入框编辑这段文字', style: { font_size: 18, color: '#334155' }, z_index: 4 };
    updateSlide({ elements: [...slide.elements, element] });
    setSelectedElementId(element.id);
    setInspectorOpen(true);
  }

  function addShape() {
    if (!editing) return;
    const element: ShapeElement = { type: 'shape', id: `shape-${Date.now()}`, shape: 'roundRect', frame: { x: 6.8, y: 3.2, w: 3.5, h: 1.6 }, fill: { color: '#EEF2FF' }, stroke: { color: '#C7D2FE', width: 1 }, z_index: 1 };
    updateSlide({ elements: [...slide.elements, element] });
    setSelectedElementId(element.id);
    setInspectorOpen(true);
  }

  function deleteElement(id: string) {
    if (!editing) return;
    markEdited();
    setDeck((current) => ({
      ...current,
      slides: current.slides.map((item) => item.id === slide.id ? stripRichHtml({ ...item, elements: item.elements.filter((element) => element.id !== id) }) : item),
    }));
    setSelectedElementId(null);
    setMessage('已删除元素');
  }

  function chooseImage(targetId: string | null = null) {
    if (!editing) return;
    replaceImageTargetRef.current = targetId;
    imageInputRef.current?.click();
  }

  function handleImageFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    if (!file.type.startsWith('image/')) {
      setMessage('请选择图片文件');
      return;
    }
    const targetId = replaceImageTargetRef.current;
    replaceImageTargetRef.current = null;
    void readImageFile(file, 1600)
      .then((asset) => {
        if (targetId) {
          updateElement(targetId, (element) => element.type === 'image' ? { ...element, src: asset.src } : element);
          setMessage('图片已替换');
          return;
        }
        // 按原图比例给一个居中的初始框，避免固定尺寸导致图片被压缩或留白。
        const ratio = asset.width / Math.max(1, asset.height);
        let width = 6;
        let height = width / ratio;
        if (height > 4) {
          height = 4;
          width = height * ratio;
        }
        const element: ImageElement = {
          type: 'image',
          id: `image-${Date.now()}`,
          frame: { x: (slide.width - width) / 2, y: (slide.height - height) / 2, w: width, h: height },
          src: asset.src,
          fit: 'contain',
          z_index: 3,
        };
        updateSlide({ elements: [...slide.elements, element] });
        setSelectedElementId(element.id);
        setInspectorOpen(true);
        setMessage('图片已插入画布');
      })
      .catch((error) => setMessage(error instanceof Error ? error.message : '图片读取失败'));
  }

  function startDrag(event: PointerEvent<HTMLDivElement>, element: SlideElement) {
    if (!editing) return;
    event.stopPropagation();
    setSelectedElementId(element.id);
    setInspectorOpen(true);
    dragRef.current = { id: element.id, startX: event.clientX, startY: event.clientY, frame: { ...element.frame } };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function moveDrag(event: PointerEvent<HTMLDivElement>) {
    if (!editing || !dragRef.current || !stageRef.current) return;
    const drag = dragRef.current;
    const stageRect = stageRef.current.getBoundingClientRect();
    const deltaX = ((event.clientX - drag.startX) / stageRect.width) * slide.width;
    const deltaY = ((event.clientY - drag.startY) / stageRect.height) * slide.height;
    updateElement(drag.id, (element) => ({ ...element, frame: { ...element.frame, x: clamp(drag.frame.x + deltaX, 0, slide.width - drag.frame.w), y: clamp(drag.frame.y + deltaY, 0, slide.height - drag.frame.h) } }));
  }

  function endDrag() {
    dragRef.current = null;
  }

  function scaleSelected(factor: number) {
    if (!editing || !selectedElement || (selectedElement.type !== 'image' && selectedElement.type !== 'shape')) return;
    const nextW = clamp(selectedElement.frame.w * factor, 0.25, slide.width);
    const nextH = clamp(selectedElement.frame.h * factor, 0.25, slide.height);
    const nextX = clamp(selectedElement.frame.x - (nextW - selectedElement.frame.w) / 2, 0, slide.width - nextW);
    const nextY = clamp(selectedElement.frame.y - (nextH - selectedElement.frame.h) / 2, 0, slide.height - nextH);
    updateElement(selectedElement.id, (element) => ({ ...element, frame: { x: nextX, y: nextY, w: nextW, h: nextH } }));
  }

  function rotateSelected(degrees: number) {
    if (!editing || !selectedElement || (selectedElement.type !== 'image' && selectedElement.type !== 'shape')) return;
    updateElement(selectedElement.id, (element) => {
      if (element.type === 'image' || element.type === 'shape') {
        const current = element.rotation ?? 0;
        return { ...element, rotation: (current + degrees + 360) % 360 };
      }
      return element;
    });
  }

  function flipSelected(axis: 'x' | 'y') {
    if (!editing || !selectedElement || (selectedElement.type !== 'image' && selectedElement.type !== 'shape')) return;
    updateElement(selectedElement.id, (element) => {
      if (element.type === 'image' || element.type === 'shape') {
        return axis === 'x' ? { ...element, flipX: !element.flipX } : { ...element, flipY: !element.flipY };
      }
      return element;
    });
  }

  function startPresentation() {
    const index = deck.slides.findIndex((item) => item.id === slide.id);
    setPresentIndex(index >= 0 ? index : 0);
    setPresenting(true);
  }

  async function handleAgentAttachmentChange(event: ChangeEvent<HTMLInputElement>) {
    const input = event.currentTarget;
    const files = Array.from(input.files ?? []);
    input.value = '';
    if (files.length === 0) return;
    const maxTotal = 10;
    const remainingSlots = Math.max(0, maxTotal - agentAttachments.length);
    const selectedFiles = files.slice(0, remainingSlots);
    if (selectedFiles.length === 0) {
      setMessage(`最多同时添加 ${maxTotal} 个附件`);
      return;
    }

    const pendingItems: AgentAttachment[] = selectedFiles.map((file, idx) => ({
      localId: `${Date.now()}-${idx}-${file.name}`,
      name: file.name,
      size: file.size,
      type: file.type,
      uploading: true,
    }));
    setAgentAttachments((current) => [...current, ...pendingItems]);
    setMessage(selectedFiles.length > 1
      ? `正在上传并解析 ${selectedFiles.length} 个附件…`
      : `正在上传并解析附件：${selectedFiles[0].name}`);

    await Promise.all(
      selectedFiles.map(async (file, idx) => {
        const localId = pendingItems[idx].localId;
        const isImage = file.type.startsWith('image/') || /\.(png|jpe?g|webp)$/i.test(file.name);
        try {
          const uploaded = await uploadAttachment(file);
          setAgentAttachments((current) =>
            current.map((item) => item.localId === localId
              ? { localId, id: uploaded.id, name: uploaded.name, size: uploaded.size, type: uploaded.content_type, uploading: false }
              : item),
          );
          setMessage(isImage
            ? `图片已上传：${uploaded.name}；提交需求后将由图片理解 Agent 判断用途`
            : uploaded.preview ? `附件已解析：${uploaded.name}` : `附件已上传，但未提取到文本：${uploaded.name}`);
        } catch (error) {
          setAgentAttachments((current) => current.filter((item) => item.localId !== localId));
          setMessage(error instanceof Error
            ? `附件「${file.name}」上传失败：${error.message}`
            : `附件「${file.name}」上传失败；请恢复后端后重新上传`);
        }
      }),
    );
  }

  const isImageAttachment = (item: AgentAttachment) => item.type.startsWith('image/') || /\.(png|jpe?g|webp)$/i.test(item.name);

  async function importAttachmentToKnowledgeBase(attachment: AgentAttachment) {
    if (!attachment?.id || isImageAttachment(attachment)) return;
    try {
      const doc = await importAttachmentToKnowledge(attachment.id);
      setMessage(`已存入参考资料：《${doc.title}》，创作时会自动检索引用`);
    } catch (error) {
      setMessage(error instanceof Error ? `存入参考资料失败：${error.message}` : '存入参考资料失败');
    }
  }

  function startRegionSelect(event: PointerEvent<HTMLDivElement>) {
    const rect = stageRef.current?.getBoundingClientRect();
    if (!rect) return;
    event.preventDefault();
    regionStartRef.current = { x: (event.clientX - rect.left) / rect.width, y: (event.clientY - rect.top) / rect.height };
    setRegionRect({ x: 0, y: 0, w: 0, h: 0 });
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function moveRegionSelect(event: PointerEvent<HTMLDivElement>) {
    if (!regionStartRef.current || !stageRef.current) return;
    const rect = stageRef.current.getBoundingClientRect();
    const cx = clamp((event.clientX - rect.left) / rect.width, 0, 1);
    const cy = clamp((event.clientY - rect.top) / rect.height, 0, 1);
    const start = regionStartRef.current;
    setRegionRect({
      x: Math.min(start.x, cx),
      y: Math.min(start.y, cy),
      w: Math.abs(cx - start.x),
      h: Math.abs(cy - start.y),
    });
  }

  function endRegionSelect() {
    regionStartRef.current = null;
    if (!regionRect || regionRect.w < 0.02 || regionRect.h < 0.02) {
      // 框太小视为误触，不生成区域指令。
      setRegionRect(null);
      setSelectMode(false);
      return;
    }
    setRegionHint({
      x: Math.round(regionRect.x * slide.width * 1000) / 1000,
      y: Math.round(regionRect.y * slide.height * 1000) / 1000,
      w: Math.round(regionRect.w * slide.width * 1000) / 1000,
      h: Math.round(regionRect.h * slide.height * 1000) / 1000,
    });
    setRegionRect(null);
    setSelectMode(false);
    setAgentScope('slide');
    setMessage('已圈选区域 · 在右侧描述要如何修改这块内容');
    window.setTimeout(() => composerTextareaRef.current?.focus(), 0);
  }

  function archiveCurrentSnapshot() {
    const hasConversation = agentMessages.some((item) => item.role === 'user');
    if (!deckHasElements(deck) && !hasConversation) return;
    const archived: HistoryEntry = {
      id: historyEntryIdRef.current,
      title: deck.title || '未命名演示文稿',
      deck,
      savedAt: new Date().toISOString(),
      messages: agentMessages,
      serverDeckId: serverDeckIdRef.current ?? undefined,
      serverProjectId: window.localStorage.getItem(SERVER_PROJECT_STORAGE_KEY) ?? undefined,
      agentSessionId: agentSessionIdRef.current ?? undefined,
    };
    setHistory((items) => upsertHistory(items, archived));
  }

  async function syncCurrentDeckBeforeSwitch() {
    const serverDeckId = serverDeckIdRef.current;
    if (!serverDeckId) return;
    try {
      await updateDeck(serverDeckId, { title: deck.title, ir: deck });
    } catch {
      // The local history snapshot above remains available when the backend is down.
    }
  }

  async function newPresentation(options: { skipArchive?: boolean } = {}) {
    setResourceSection(null);
    agentRunRef.current += 1;
    if (!options.skipArchive) archiveCurrentSnapshot();
    await syncCurrentDeckBeforeSwitch();
    const freshDeck = makeBlankDeck();
    historyEntryIdRef.current = freshDeck.deck_id;
    window.localStorage.setItem(ACTIVE_HISTORY_ENTRY_STORAGE_KEY, freshDeck.deck_id);
    window.localStorage.removeItem(ACTIVE_SERVER_DECK_STORAGE_KEY);
    window.localStorage.removeItem(ACTIVE_AGENT_SESSION_STORAGE_KEY);
    setDeck(freshDeck);
    setWorkspaceMode('start');
    setSelectedSlideId('slide-1');
    setJob(null);
    setAgentBusy(false);
    setAgentConnection('disconnected');
    setAgentActivity('');
    setAgentElapsedMs(0);
    setAgentTrace([]);
    setStreamingReply(null);
    setPendingPlan(null);
    setAgentPrompt('');
    setAgentAttachments([]);
    setAgentScope('deck');
    setSelectedTemplate(null);
    setMention(null);
    setAgentMessages([{ role: 'agent', text: '新的空白画布已准备好。告诉我你想生成什么。' }]);
    setMessage('空白画布已准备好 · 等待 Agent');
    serverDeckIdRef.current = null;
    agentSessionIdRef.current = null;
  }

  function openVersions() {
    const deckId = serverDeckIdRef.current;
    if (!deckId) {
      setMessage('本地画布还没有服务端版本记录，AI 生成后会自动创建');
      return;
    }
    setVersionsOpen(true);
    setVersions([]);
    void listDeckVersions(deckId)
      .then((rows) => setVersions(rows))
      .catch((error) => setMessage(error instanceof Error ? `版本加载失败：${error.message}` : '版本加载失败'));
  }

  async function restoreVersion(entry: DeckVersionInfo) {
    const deckId = serverDeckIdRef.current;
    if (!deckId) return;
    if (!window.confirm(`恢复到 v${entry.version}（${entry.label}）？当前内容会先自动存为新版本，可随时再恢复回来。`)) return;
    try {
      const restored = await restoreDeckVersion(deckId, entry.version);
      setDeck(restored.ir);
      setVersionsOpen(false);
      setMessage(`已恢复到 v${entry.version}，当前内容已存为 v${restored.version}`);
    } catch (error) {
      setMessage(error instanceof Error ? `版本恢复失败：${error.message}` : '版本恢复失败');
    }
  }

  async function deleteHistoryEntry(entry: HistoryEntry) {
    const isCurrent = entry.id === historyEntryIdRef.current;
    const confirmed = window.confirm(
      `删除「${entry.title}」？服务端的对话记录、生成版本和 PPT 文件会一并删除，且不可恢复。`,
    );
    if (!confirmed) return;
    if (entry.serverDeckId) {
      try {
        await deleteDeck(entry.serverDeckId);
      } catch (error) {
        // 服务端可能早已不存在（重装/换库）；此时仍然清理本地记录。
        setMessage(error instanceof Error ? `服务端删除失败，仅移除本地记录：${error.message}` : '服务端删除失败，仅移除本地记录');
      }
    }
    setHistory((items) => items.filter((item) => item.id !== entry.id));
    if (isCurrent) {
      // 删除的是当前打开的项目：回到新建状态，跳过归档以免已删条目被写回历史。
      await newPresentation({ skipArchive: true });
      return;
    }
    setMessage(`已删除历史项目：${entry.title}`);
  }

  async function restoreHistory(entry: HistoryEntry) {
    if (entry.id === historyEntryIdRef.current) {
      setMessage(`当前已打开：${entry.title}`);
      return;
    }
    setResourceSection(null);
    agentRunRef.current += 1;
    const switchId = agentRunRef.current;
    archiveCurrentSnapshot();
    await syncCurrentDeckBeforeSwitch();
    historyEntryIdRef.current = entry.id;
    serverDeckIdRef.current = entry.serverDeckId ?? null;
    agentSessionIdRef.current = entry.agentSessionId ?? null;
    window.localStorage.setItem(ACTIVE_HISTORY_ENTRY_STORAGE_KEY, entry.id);
    if (entry.serverDeckId) window.localStorage.setItem(ACTIVE_SERVER_DECK_STORAGE_KEY, entry.serverDeckId);
    else window.localStorage.removeItem(ACTIVE_SERVER_DECK_STORAGE_KEY);
    if (entry.agentSessionId) window.localStorage.setItem(ACTIVE_AGENT_SESSION_STORAGE_KEY, entry.agentSessionId);
    else window.localStorage.removeItem(ACTIVE_AGENT_SESSION_STORAGE_KEY);
    setDeck(entry.deck);
    setWorkspaceMode('editor');
    setSelectedSlideId(entry.deck.slides[0]?.id ?? 'slide-1');
    setJob(null);
    setPendingPlan(null);
    setAgentScope('slide');
    setAgentBusy(false);
    setAgentConnection('disconnected');
    setAgentActivity('');
    setAgentElapsedMs(0);
    setAgentTrace([]);
    setStreamingReply(null);
    setAgentPrompt('');
    setAgentAttachments([]);
    setSelectedTemplate(null);
    setMention(null);
    setAgentMessages(entry.messages?.length ? entry.messages : [
      { role: 'agent', text: '已恢复这份演示文稿。你可以继续上次的修改。' },
    ]);
    setMessage(`已恢复历史项目：${entry.title}`);

    if (!entry.serverDeckId) return;
    try {
      const [fresh, sessions] = await Promise.all([
        getDeck(entry.serverDeckId),
        listDeckAgentSessions(entry.serverDeckId),
      ]);
      if (agentRunRef.current !== switchId) return;
      setDeck(fresh.ir);
      setSelectedSlideId(fresh.ir.slides[0]?.id ?? 'slide-1');
      const latestSession = sessions[0];
      if (latestSession) {
        agentSessionIdRef.current = latestSession.id;
        window.localStorage.setItem(ACTIVE_AGENT_SESSION_STORAGE_KEY, latestSession.id);
        const persisted = await listAgentMessages(latestSession.id);
        if (agentRunRef.current !== switchId) return;
        const restoredMessages: AgentMessage[] = persisted.map((item) => ({
          role: item.role === 'user' ? 'user' : 'agent',
          text: item.content,
        }));
        if (restoredMessages.length) setAgentMessages(restoredMessages);
      }
      setHistory((items) => upsertHistory(items, {
        ...entry,
        title: fresh.title,
        deck: fresh.ir,
        savedAt: new Date().toISOString(),
        serverDeckId: fresh.id,
        agentSessionId: latestSession?.id,
      }));
    } catch {
      if (agentRunRef.current === switchId) {
        setMessage(`已从本地记录恢复：${entry.title} · 后端暂不可用`);
      }
    }
  }

  async function ensureServerDeck(): Promise<{ projectId: string; deckId: string }> {
    let serverProjectId = window.localStorage.getItem(SERVER_PROJECT_STORAGE_KEY);
    if (!serverProjectId) {
      const project = await createProject(deck.title || '未命名项目');
      serverProjectId = project.id;
      window.localStorage.setItem(SERVER_PROJECT_STORAGE_KEY, serverProjectId);
      setProjectId(serverProjectId);
    }
    if (!serverDeckIdRef.current) {
      const created = await createDeck(serverProjectId, deck.title || '未命名演示文稿', deck);
      serverDeckIdRef.current = created.id;
      window.localStorage.setItem(ACTIVE_SERVER_DECK_STORAGE_KEY, created.id);
      setDeck(created.ir);
    } else {
      await updateDeck(serverDeckIdRef.current, { title: deck.title, ir: deck });
    }
    const serverDeckId = serverDeckIdRef.current;
    if (!serverDeckId) throw new Error('后端画布未创建');
    return { projectId: serverProjectId, deckId: serverDeckId };
  }

  async function exportPptx() {
    if (generating) return;
    setGenerating(true);
    setMessage(highFidelityMode ? '正在下载 PPTAgent 高保真 PPTX…' : '正在渲染当前画布为 PPTX…');
    try {
      const { deckId } = await ensureServerDeck();
      if (!highFidelityMode) {
        const queued = await generateDeck(deckId);
        const completed = await waitForJob(queued.id);
        if (completed.status !== 'completed') {
          throw new Error(completed.error || 'PPTX 渲染失败');
        }
        setJob(completed);
      }
      const link = document.createElement('a');
      link.href = deckDownloadUrl(deckId);
      link.download = `${deck.title || 'presentation'}.pptx`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setMessage(highFidelityMode ? '高保真 PPTX 已下载' : 'PPTX 已生成，可在浏览器下载中查看');
    } catch (error) {
      setMessage(error instanceof Error ? `PPTX 导出失败：${error.message}` : 'PPTX 导出失败');
    } finally {
      setGenerating(false);
    }
  }

  function handleAgentEvent(
    event: AgentEvent,
    generationId: number,
    runId: string,
    targetSlideId: string | null,
    onIrApplied: () => void,
  ) {
    if (agentRunRef.current !== generationId) return;
    if (event.event_type === 'run.progress') {
      const progress = typeof event.payload.message === 'string' ? event.payload.message : 'Agent 正在处理…';
      setAgentActivity(progress);
      appendTrace({ label: '进度', detail: progress });
      setMessage(progress);
    }
    if (event.event_type === 'agent.task_started') {
      const taskId = typeof event.payload.task_id === 'string' ? event.payload.task_id : '';
      const role = typeof event.payload.agent_type === 'string' ? event.payload.agent_type : 'agent';
      const attempt = Number(event.payload.attempt ?? 1);
      if (taskId) agentTaskStartedAtRef.current[taskId] = Date.now();
      const label = AGENT_ROLE_LABELS[role] ?? role;
      setAgentActivity(`${label}正在处理`);
      appendTrace({ label, detail: `开始处理${attempt > 1 ? `（第 ${attempt} 次尝试）` : ''}` });
    }
    if (event.event_type === 'agent.task_completed') {
      const taskId = typeof event.payload.task_id === 'string' ? event.payload.task_id : '';
      const role = typeof event.payload.agent_type === 'string' ? event.payload.agent_type : 'agent';
      const latency = Number(event.payload.latency_ms ?? (taskId ? Date.now() - (agentTaskStartedAtRef.current[taskId] ?? Date.now()) : 0));
      const label = AGENT_ROLE_LABELS[role] ?? role;
      setAgentActivity(`${label}已完成`);
      appendTrace({ label, detail: '已完成', elapsedMs: latency, tone: 'success' });
    }
    if (event.event_type === 'agent.task_failed') {
      const role = typeof event.payload.agent_type === 'string' ? event.payload.agent_type : 'agent';
      const detail = typeof event.payload.error === 'string' ? event.payload.error : '未知错误';
      const label = AGENT_ROLE_LABELS[role] ?? role;
      setAgentActivity(`${label}需要重试或降级`);
      appendTrace({ label, detail, tone: 'warning' });
    }
    if (event.event_type === 'rag.retrieved') {
      const count = Number(event.payload.count ?? 0);
      const citations = Array.isArray(event.payload.citations) ? event.payload.citations : [];
      appendTrace({ label: '知识检索', detail: `找到 ${count} 条相关资料${citations.length ? `：${citations.map((item) => String(item.title ?? '')).filter(Boolean).slice(0, 3).join('、')}` : ''}`, tone: 'success' });
    }
    if (event.event_type === 'memory.retrieved') {
      appendTrace({ label: '长期记忆', detail: `召回 ${Number(event.payload.count ?? 0)} 条项目偏好`, tone: 'success' });
    }
    if (event.event_type === 'skill.available') {
      const selected = Array.isArray(event.payload.selected) ? event.payload.selected : [];
      appendTrace({ label: '技能路由', detail: selected.length ? `本轮使用：${selected.slice(0, 4).join('、')}` : '未选择额外技能' });
    }
    if (event.event_type === 'image.analysis_ready') {
      const images = Array.isArray(event.payload.images) ? event.payload.images : [];
      const summaries = images.map((image) => {
        const kind = typeof image.asset_type === 'string' ? image.asset_type : 'unknown';
        const intent = typeof image.intent === 'string' ? image.intent : 'unknown';
        const summary = typeof image.summary === 'string' ? image.summary : '';
        const confirmation = image.needs_confirmation ? '，请确认用途' : '';
        return `图片识别：${kind} / ${intent}${summary ? ` — ${summary}` : ''}${confirmation}`;
      });
      if (summaries.length) {
        summaries.forEach((summary) => appendTrace({ label: '图片理解', detail: summary }));
        setAgentActivity('图片素材已理解');
        setMessage('图片用途已分析');
      }
    }
    if (event.event_type === 'brand.applied') {
      const overrides = event.payload.overrides ?? {};
      const parts: string[] = [];
      if (overrides.accent) parts.push(`主色 ${overrides.accent}`);
      if (overrides.secondary) parts.push(`辅色 ${overrides.secondary}`);
      if (overrides.display) parts.push(`字体 ${overrides.display}`);
      if (parts.length) {
        appendTrace({ label: '品牌规范', detail: `已应用：${parts.join(' · ')}`, tone: 'success' });
      }
    }
    if (event.event_type === 'images.sourced') {
      const count = Number(event.payload.count ?? 0);
      const skipped = Number(event.payload.skipped ?? 0);
      appendTrace({
        label: '自动配图',
        detail: count > 0 ? `已为 ${count} 页插入素材图片${skipped ? `，${skipped} 页未找到合适的图` : ''}` : '未找到合适的图片素材，已跳过',
        tone: count > 0 ? 'success' : 'warning',
      });
    }
    if (event.event_type === 'intent.resolved') {
      const mode = String(event.payload.mode ?? 'chat');
      if (mode !== 'chat') setPendingPlan(null);
      appendTrace({ label: '意图识别', detail: mode === 'chat' ? '直接对话' : mode === 'plan' ? '整合会话记忆，生成方案' : '执行 PPT 修改' });
    }
    if (event.event_type === 'plan.proposed') {
      const plan = event.payload.plan as AgentPlan | undefined;
      if (plan && Array.isArray(plan.slides) && plan.slides.length > 0) {
        setPendingPlan({ runId, plan, after: event.sequence, status: 'pending' });
        setWorkspaceMode('editor');
        setAgentMessages((messages) => [...messages, { role: 'agent', text: '方案已生成，请先确认，再生成 PPT。' }]);
        setMessage('方案已生成 · 等待确认');
      }
    }
    if (event.event_type === 'chat.delta') {
      const text = typeof event.payload.text === 'string' ? event.payload.text : '';
      if (text) setStreamingReply((current) => (current ?? '') + text);
    }
    if (event.event_type === 'chat.completed') {
      const reply = typeof event.payload.reply === 'string' ? event.payload.reply : '我已理解你的问题。';
      setStreamingReply(null);
      setAgentMessages((messages) => [...messages, { role: 'agent', text: reply }]);
      setAgentActivity('已回答，画布未修改');
      appendTrace({ label: '对话', detail: '已完成', tone: 'success' });
      setMessage('已回答 · 画布未修改');
    }
    if (event.event_type === 'deck.ir_updated' && event.payload.ir) {
      const updatedDeck = event.payload.ir as DeckIR;
      const eventTarget = typeof event.payload.target_slide_id === 'string' ? event.payload.target_slide_id : targetSlideId;
      const nextSlide = updatedDeck.slides.find((item) => item.id === eventTarget)
        ?? updatedDeck.slides.find((item) => item.id === slide.id)
        ?? updatedDeck.slides[0];
      onIrApplied();
      setDeck(updatedDeck);
      if (updatedDeck.slides.some((item) => Boolean(slideRichHtml(item)))) {
        setCanvasMode('preview');
      }
      // 立即把生成好的 Deck 写入历史列表，避免防抖前切换或刷新丢记录。
      setHistory((items) => upsertHistory(items, {
        id: historyEntryIdRef.current,
        title: updatedDeck.title || '未命名演示文稿',
        deck: updatedDeck,
        savedAt: new Date().toISOString(),
        serverDeckId: serverDeckIdRef.current ?? undefined,
        serverProjectId: window.localStorage.getItem(SERVER_PROJECT_STORAGE_KEY) ?? undefined,
        agentSessionId: agentSessionIdRef.current ?? undefined,
      }));
      setWorkspaceMode('editor');
      if (nextSlide) {
        setSelectedSlideId(nextSlide.id);
      }
    }
    if (event.event_type === 'run.failed') {
      throw new Error(String(event.payload.error || 'Agent 运行失败'));
    }
  }

  function handleAgentStreamStatus(status: AgentStreamStatus) {
    setAgentConnection(status.state);
    if (status.state === 'reconnecting') {
      const seconds = ((status.delayMs ?? 0) / 1000).toFixed(1);
      setAgentActivity('连接暂时中断，正在恢复');
      appendTrace({ label: '连接恢复', detail: `第 ${status.attempt} 次尝试，约 ${seconds} 秒后续连`, tone: 'warning' });
      setMessage('Agent 连接中断，正在续连…');
    }
  }

  async function confirmAgentPlan() {
    if (!pendingPlan || pendingPlan.status === 'generating' || agentBusy) return;
    const plan = pendingPlan;
    const generationId = agentRunRef.current + 1;
    let appliedIr = false;
    agentRunRef.current = generationId;
    agentStartedAtRef.current = Date.now();
    setAgentElapsedMs(0);
    setAgentConnection('connecting');
    setAgentActivity('正在建立实时连接');
    setAgentTrace([]);
    agentTaskStartedAtRef.current = {};
    setPendingPlan({ ...plan, status: 'generating' });
    setAgentBusy(true);
    setMessage('正在按方案生成 PPT…');
    appendTrace({ label: '执行', detail: '方案已确认，开始排版与渲染' });
    try {
      const run = await confirmAgentRun(plan.runId);
      const completed = await streamAgentEvents(
        run.id,
        (event) => handleAgentEvent(event, generationId, run.id, null, () => { appliedIr = true; }),
        { after: plan.after, onStatus: handleAgentStreamStatus },
      );
      if (agentRunRef.current !== generationId) return;
      if (completed.status === 'completed') {
        setPendingPlan(null);
        setJob({ id: completed.id, deck_id: completed.deck_id, status: completed.status, current_step: completed.current_step, error: completed.error });
        setWorkspaceMode('editor');
        setAgentScope('slide');
        setAgentMessages((messages) => [...messages, { role: 'agent', text: 'PPT 已按方案生成，可继续用 AI 修改或在画布中调整。' }]);
        setMessage('Agent 已完成 · 画布内容可编辑');
      }
    } catch (error) {
      if (agentRunRef.current !== generationId) return;
      const detail = error instanceof Error ? error.message : '生成失败';
      if (appliedIr) setWorkspaceMode('editor');
      setPendingPlan({ ...plan, status: 'pending' });
      setAgentMessages((messages) => [...messages, { role: 'agent', text: `按方案生成失败：${detail}。可以重试，或继续描述修改。` }]);
      setMessage('方案生成失败 · 可重试');
    } finally {
      if (agentRunRef.current === generationId) {
        setAgentBusy(false);
        setAgentConnection('disconnected');
      }
    }
  }

  async function submitAgent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const prompt = agentPrompt.trim();
    if ((!prompt && agentAttachments.length === 0) || agentBusy || anyAttachmentUploading) return;
    const attachments = agentAttachments;
    const wasCreating = workspaceMode === 'start';
    const requestText = prompt || '请根据这些附件资料生成一份演示文稿';
    const targetSlideId = !wasCreating && agentScope === 'slide' ? slide.id : null;
    const selectedSkillNames = selectedSkillName === 'auto' ? [] : [selectedSkillName];
    const scopeLabel = wasCreating ? '' : targetSlideId ? '（仅当前页）' : '（整份）';
    // 范围不能只展示在聊天气泡里；后端和模型也必须收到同一份明确指令。
    const requestForAgent = !wasCreating && !targetSlideId
      ? `${requestText}\n编辑范围：整份演示文稿。`
      : requestText;
    const attachmentNamesLine = attachments.length ? `\n📎 ${attachments.map((item) => item.name).join('、')}` : '';
    const userMessage = `${requestText}${scopeLabel}${selectedTemplateMeta ? `\n🎨 模板：${selectedTemplateMeta.name}` : ''}${selectedSkillNames.length ? `\n◇ 技能：${selectedSkillNames.join('、')}` : ''}${attachmentNamesLine}`;
    const runId = agentRunRef.current + 1;
    let appliedIr = false;
    let serverRunStarted = false;
    agentRunRef.current = runId;
    agentStartedAtRef.current = Date.now();
    setAgentElapsedMs(0);
    setAgentConnection('connecting');
    setAgentActivity('正在建立实时连接');
    setAgentTrace([]);
    agentTaskStartedAtRef.current = {};
    setMention(null);
    setStreamingReply(null);
    setAgentBusy(true);
    const attachmentIsImage = attachments.some((item) => isImageAttachment(item));
    setAgentMessages((messages) => [...messages, { role: 'user', text: userMessage }]);
    appendTrace({
      label: attachments.length ? (attachmentIsImage ? '图片素材' : '参考附件') : '需求理解',
      detail: attachments.length
        ? `已接收 ${attachments.length} 个附件（${attachments.map((item) => item.name).join('、')}），正在读取并分析`
        : '正在识别对话、方案生成或 PPT 修改意图',
    });
    setAgentPrompt('');
    setAgentAttachments([]);
    setRegionHint(null);
    setMessage('Agent 正在理解你的消息…');

    try {
      const { projectId: serverProjectId, deckId: serverDeckId } = await ensureServerDeck();
      if (!agentSessionIdRef.current) {
        const createdSession = await createAgentSession(serverProjectId, serverDeckId);
        agentSessionIdRef.current = createdSession.id;
        window.localStorage.setItem(ACTIVE_AGENT_SESSION_STORAGE_KEY, createdSession.id);
      }
      const sessionId = agentSessionIdRef.current;
      if (!sessionId) throw new Error('Agent 会话未创建');
      const run = await sendAgentMessage(
        sessionId,
        requestForAgent,
        attachments.map((item) => ({ id: item.id, name: item.name, size: item.size, content_type: item.type || 'application/octet-stream' })),
        targetSlideId,
        selectedSkillNames,
        selectedTemplate,
        targetSlideId ? regionHint : null,
      );
      serverRunStarted = true;
      const completed = await streamAgentEvents(
        run.id,
        (event) => handleAgentEvent(event, runId, run.id, targetSlideId, () => { appliedIr = true; }),
        { onStatus: handleAgentStreamStatus },
      );
      if (completed.status === 'awaiting_confirmation') {
        setMessage('方案已生成 · 等待确认');
        return;
      }
      setJob({ id: completed.id, deck_id: completed.deck_id, status: completed.status, current_step: completed.current_step, error: completed.error });
      if (completed.mode === 'chat') {
        setMessage('已回答 · 画布未修改');
        return;
      }
      setWorkspaceMode('editor');
      if (wasCreating) setAgentScope('slide');
      setAgentMessages((messages) => [...messages, { role: 'agent', text: `生成完成，${targetSlideId ? '当前页' : '整份演示文稿'}已更新到画布，现在可以继续编辑。` }]);
      setMessage('Agent 已完成 · 画布内容可编辑');
    } catch (error) {
      if (appliedIr) {
        const detail = error instanceof Error ? error.message : '渲染未完成';
        setWorkspaceMode('editor');
        setJob({ id: `failed-${Date.now()}`, deck_id: deck.deck_id, status: 'failed', current_step: 'render_failed', error: detail });
        setAgentMessages((messages) => [...messages, { role: 'agent', text: `画布内容已更新，但 PPT 渲染失败：${detail}` }]);
        setMessage('画布已更新 · PPT 渲染失败');
        return;
      }
      if (serverRunStarted) {
        const detail = error instanceof Error ? error.message : 'Agent 运行失败';
        setAgentMessages((messages) => [...messages, { role: 'agent', text: `服务端任务失败：${detail}。执行轨迹已保留，可检查模型配置后重试。` }]);
        setMessage('Agent 任务失败 · 未覆盖当前画布');
        return;
      }
      // The local fallback keeps the canvas usable when the optional backend is not running.
      setPendingPlan(null);
      const fallbackSlideId = targetSlideId ?? slide.id;
      const elements = makeLocalAgentElements(requestText);
      setDeck((current) => ({ ...current, slides: current.slides.map((item) => item.id === fallbackSlideId ? { ...item, elements, notes: `Generated locally from: ${requestText}${attachments.length ? `\nAttachment: ${attachments.map((a) => a.name).join(', ')}` : ''}` } : item) }));
      setWorkspaceMode('editor');
      setSelectedSlideId(fallbackSlideId);
      setJob({ id: `local-${Date.now()}`, deck_id: deck.deck_id, status: 'completed', current_step: 'local_render' });
      setAgentMessages((messages) => [...messages, { role: 'agent', text: `后端暂不可用，已使用本地演示模式生成。${attachmentIsImage ? '本地演示模式不能理解或应用上传图片；启动后端后重新提交即可。' : ''}${error instanceof Error ? `（${error.message}）` : ''}` }]);
      setMessage('本地演示模式 · 启动后端后可使用真实 Agent');
    } finally {
      if (agentRunRef.current === runId) {
        setAgentBusy(false);
        setAgentConnection('disconnected');
        setStreamingReply(null);
      }
    }
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark">D</div><div><strong>Deckly</strong><span>PPT Agent</span></div></div>
        <button className="new-ppt-button" onClick={() => void newPresentation()}><span>＋</span>新建 PPT</button>
        <nav className="main-nav"><button className={`nav-item ${resourceSection === 'templates' ? 'active' : ''}`} onClick={() => setResourceSection('templates')} title="10 套内置视觉风格，可 @ 引用"><span>▦</span>模板库</button><button className={`nav-item ${resourceSection === 'inspiration' ? 'active' : ''}`} onClick={() => setResourceSection('inspiration')} title="贴入行业报告、产品卖点、案例，创作时自动检索引用"><span>✦</span>参考资料</button><button className={`nav-item ${resourceSection === 'brand' ? 'active' : ''}`} onClick={() => setResourceSection('brand')} title="品牌色与字体会强制用于生成结果"><span>◫</span>品牌规范</button><button className={`nav-item ${resourceSection === 'skills' ? 'active' : ''}`} onClick={() => setResourceSection('skills')} title="Agent 的专项能力，支持外部 SKILL.md"><span>◇</span>技能插件</button></nav>
        <div className="sidebar-label">历史项目</div>
        {history.length === 0 ? <div className="project-card"><span className="project-dot" /><div><strong>Canvas Workspace</strong><small>{projectId ? `ID ${projectId.slice(0, 8)}` : '未连接'}</small></div></div> : history.map((entry) => (
          <div
            key={entry.id}
            className="project-card history-project-card"
            role="button"
            tabIndex={0}
            onClick={() => restoreHistory(entry)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                restoreHistory(entry);
              }
            }}
            title="恢复这个历史项目"
          >
            <span className="project-dot" /><div><strong>{entry.title}</strong><small>{new Date(entry.savedAt).toLocaleString()}</small></div>
            <button type="button" className="history-delete" title="删除这个历史项目" aria-label={`删除 ${entry.title}`} onClick={(event) => { event.stopPropagation(); void deleteHistoryEntry(entry); }}>×</button>
          </div>
        ))}
        <div className="sidebar-footer sidebar-footer-click" role="button" tabIndex={0} title="配置模型 API Key" onClick={() => setModelSettingsOpen(true)} onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setModelSettingsOpen(true); } }}>
          <span className="avatar">魏</span><div><strong>创作者</strong><small>模型设置 ⚙</small></div><span className="more">⚙</span>
        </div>
      </aside>

      <main className="workspace">
        <header className="topbar">
          <div className="breadcrumbs"><span>{resourceSection ? 'Agent 资源中心' : '画布工作台'}</span>{resourceSection ? <><b>/</b><strong>{resourceSection === 'templates' ? '模板库' : resourceSection === 'inspiration' ? '参考资料' : resourceSection === 'brand' ? '品牌规范' : '技能插件'}</strong></> : workspaceMode === 'editor' && <><b>/</b><input value={deck.title} onChange={(event) => updateDeckTitle(event.target.value)} aria-label="Deck title" /></>}</div>
          {resourceSection ? <div className="top-actions"><button className="ghost-button" onClick={() => setResourceSection(null)}>返回画布</button></div> : workspaceMode === 'start' ? <div className="top-actions"><span className="local-mode">AI 创作模式</span></div> : <div className="top-actions"><span className={`status-dot ${job?.status === 'completed' ? 'success' : ''}`} /><span className="save-state">{message}</span><span className="local-mode">{highFidelityMode ? 'PPTAgent 高保真' : serverDeckIdRef.current ? '已连接 Agent' : '本地模式'}</span><button className="ghost-button" onClick={openVersions}>版本</button><button className="primary-button" onClick={exportPptx} disabled={generating}>{generating ? '处理中…' : highFidelityMode ? '下载高保真 PPTX' : '导出 PPTX'}</button></div>}
        </header>
        <input ref={agentAttachmentInputRef} className="hidden-input" type="file" multiple accept=".pdf,.docx,.pptx,.txt,.md,.markdown,.csv,.json,.png,.jpg,.jpeg,.webp" onChange={handleAgentAttachmentChange} />

        {resourceSection ? <ResourceHub section={resourceSection} onSelectTemplate={(templateId) => { setSelectedTemplate(templateId); setResourceSection(null); }} /> : workspaceMode === 'start' ? (
          <section className="creation-screen">
            <div className="creation-hero">
              <div className="creation-mark">✦</div>
              <span className="eyebrow">DECKLY PPT AGENT</span>
              <h1>从一个想法开始你的演示文稿</h1>
              <p>告诉我主题、受众和风格，Agent 会生成一份可继续编辑的 PPT。</p>
            </div>
            <form className="creation-composer" onSubmit={submitAgent}>
              <div className="composer-options"><SkillPicker skills={availableSkills} value={selectedSkillName} onChange={setSelectedSkillName} disabled={agentBusy} autoLabel="自动选择" /></div>
              {agentAttachments.length > 0 && (
                <div className="attachment-chip-list">
                  {agentAttachments.map((item) => (
                    <div key={item.localId} className="attachment-chip">
                      <span>📎</span>
                      <span className="attachment-name">{item.name}</span>
                      <small>{item.uploading ? '上传中…' : formatFileSize(item.size)}</small>
                      {!item.uploading && !isImageAttachment(item) && <button type="button" onClick={() => void importAttachmentToKnowledgeBase(item)} title="把这份附件存入参考资料，之后创作会自动检索引用">＋ 资料</button>}
                      <button type="button" onClick={() => setAgentAttachments((current) => current.filter((x) => x.localId !== item.localId))} aria-label={`移除附件 ${item.name}`}>×</button>
                    </div>
                  ))}
                </div>
              )}
              {selectedTemplateMeta && <div className="attachment-chip template-chip"><span>🎨</span><span className="attachment-name">{selectedTemplateMeta.name}</span><small>本次生成锁定该风格</small><button type="button" onClick={() => setSelectedTemplate(null)} aria-label="移除模板">×</button></div>}
              <div className="composer-textarea">
                <textarea ref={composerTextareaRef} value={agentPrompt} onChange={handleComposerChange} onKeyDown={handleAgentComposerKeyDown} onBlur={() => setMention(null)} placeholder="输入你想创作的内容，@ 可引用模板或技能，支持一次上传多个文档/图片…" rows={5} aria-label="开始创作" />
                {mention && <MentionMenu items={mentionItems} activeIndex={mention.index} onPick={applyMention} />}
              </div>
              <div className="creation-composer-footer"><div className="composer-tools"><button type="button" className="attachment-button" onClick={() => agentAttachmentInputRef.current?.click()}>📎 上传附件{agentAttachments.length > 0 ? ` (${agentAttachments.length})` : ''}</button><span>{agentBusy ? agentActivity : anyAttachmentUploading ? '正在上传并解析附件…' : '支持多文件上传 · Enter 发送 · @ 引用'}</span></div><button type="submit" disabled={agentSubmitDisabled}>{agentBusy ? '处理中…' : '生成方案'} <span>↗</span></button></div>
            </form>
            <AgentThinkingCard busy={agentBusy} connection={agentConnection} activity={agentActivity} elapsedMs={agentElapsedMs} trace={agentTrace} variant="creation" />
            {(streamingReply !== null || agentMessages.some((m) => m.role === 'user')) && !pendingPlan && (
              <div className="creation-chat-log" aria-live="polite">
                {agentMessages.slice(-4).map((msg, idx) => (
                  <div key={`start-msg-${idx}`} className={`agent-message ${msg.role}`}>
                    <span className="agent-avatar">{msg.role === 'agent' ? '✦' : '你'}</span>
                    <p style={{ maxWidth: '100%', whiteSpace: 'pre-wrap' }}>{msg.text}</p>
                  </div>
                ))}
                {streamingReply !== null && (
                  <div className="agent-message agent streaming">
                    <span className="agent-avatar">✦</span>
                    <p style={{ maxWidth: '100%', whiteSpace: 'pre-wrap' }}>{streamingReply}<span className="stream-caret" /></p>
                  </div>
                )}
              </div>
            )}
            <div className="creation-suggestions"><span>试试：</span><button type="button" onClick={() => setAgentPrompt('为 AI 产品做一份 5 页发布会 PPT')}>产品发布会</button><button type="button" onClick={() => setAgentPrompt('制作一份简洁的季度业务复盘 PPT')}>季度复盘</button><button type="button" onClick={() => setAgentPrompt('做一份面向投资人的创业项目介绍 PPT')}>项目介绍</button></div>
            <p className="fidelity-tip">高保真排版（PPTAgent）视觉质量更高，但生成后不可逐元素编辑；需要手动微调时请使用可编辑模式。</p>
            {pendingPlan && <AgentPlanCard plan={pendingPlan.plan} status={pendingPlan.status} busy={agentBusy} onConfirm={confirmAgentPlan} />}
          </section>
        ) : (
        <div className="editor-layout">
          <section className="slides-panel">
            <div className="panel-heading"><div><span className="eyebrow">STORYBOARD</span><h2>演示文稿</h2></div><button className="present-button" onClick={startPresentation} title="从当前页播放幻灯片" aria-label="播放幻灯片">▶ 播放</button></div>
            <div className="slide-count">{deck.slides.length} 个页面</div>
            <div className="slide-list">
              {deck.slides.map((item, index) => (
                <div
                  key={item.id}
                  className={`slide-card ${item.id === slide.id ? 'selected' : ''}`}
                  role="button"
                  tabIndex={0}
                  onClick={() => setSelectedSlideId(item.id)}
                  onKeyDown={(event) => {
                    if (event.target !== event.currentTarget) return;
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      event.stopPropagation();
                      setSelectedSlideId(item.id);
                    }
                  }}
                >
                  <div className="slide-number">{String(index + 1).padStart(2, '0')}</div>
                  <div className="thumbnail" style={backgroundStyle(item.background)}>
                    {slideRichHtml(item)
                      ? <RichSlideFrame html={slideRichHtml(item)!} />
                      : item.elements.map((element) => <div key={element.id} className={`thumb-element ${element.type}`} style={elementStyle(element, item)} />)}
                  </div>
                  <span className="slide-name">{index === 0 ? '封面' : `页面 ${index + 1}`}</span>
                </div>
              ))}
            </div>
          </section>

          <section className="canvas-panel">
            <div className="canvas-toolbar"><div className="toolbar-group"><span className={`canvas-mode-label ${editing ? 'is-edit' : ''} ${highFidelityMode ? 'is-locked' : ''}`}>{highFidelityMode ? '高保真 · 只读' : editing ? '元素编辑' : currentRichHtml ? '高颜值预览' : '预览'}</span><div className="canvas-mode-switch" role="group" aria-label="画布编辑模式"><button type="button" className={!editing ? 'active' : ''} onClick={() => { setCanvasMode('preview'); setSelectedElementId(null); }} title="Gamma 风格高颜值预览视图">{deckHasRichHtml ? '高颜值预览' : '不可编辑'}</button><button type="button" className={editing ? 'active' : ''} disabled={highFidelityMode} onClick={() => { setCanvasMode('edit'); setSelectMode(false); setRegionRect(null); }} title={highFidelityMode ? '高保真 Deck 由 PPTAgent 渲染，为保证版式还原不可逐元素编辑' : '切换到元素编辑模式，可拖动位置、修改文字与样式'}>元素编辑</button></div><button className={`tool-button ${selectMode ? 'active' : ''}`} onClick={() => { setSelectMode((value) => !value); setRegionRect(null); setSelectedElementId(null); }} title="框选一块区域，让 AI 只修改这块内容">⬚ 圈选</button><div className="watermark-menu"><input ref={bgImageInputRef} className="hidden-input" type="file" accept="image/*" onChange={handleBgImageFileChange} /><button type="button" className={`tool-button ${bgMenuOpen ? 'active' : ''}`} onClick={() => { setBgMenuOpen((v) => !v); setWatermarkMenuOpen(false); }} title="更换当前页或整份 PPT 的背景色或背景图">🎨 背景</button>{bgMenuOpen && <><div className="picker-backdrop" onClick={() => setBgMenuOpen(false)} /><div className="watermark-pop"><div className="watermark-pop-title">更换页面背景（支持预览与导出）</div><div className="bg-swatch-row">{[{ label: '企业深蓝', color: '#0B1736' }, { label: '浅灰白', color: '#F6F8FC' }, { label: '纯白', color: '#FFFFFF' }, { label: '暖象牙', color: '#F4EFE7' }, { label: '深空黑蓝', color: '#06131F' }, { label: '自然浅绿', color: '#F1F0E5' }].map((item) => (<button key={item.color} type="button" className="bg-swatch" style={{ background: item.color }} title={item.label} onClick={() => applySlideBackground({ color: item.color, image: null }, 'slide')} />))}</div><div className="bg-custom-row"><label><span>自定义颜色</span><input type="color" value={slide.background.color || '#F6F8FC'} onChange={(event) => applySlideBackground({ color: event.target.value, image: null }, 'slide')} /></label><button type="button" onClick={() => { applySlideBackground({ color: slide.background.color || '#F6F8FC', image: slide.background.image ?? null }, 'all'); setBgMenuOpen(false); }}>应用到全部页</button></div><div className="watermark-actions"><button type="button" className="primary" onClick={() => bgImageInputRef.current?.click()}>上传背景图</button><button type="button" onClick={() => { applySlideBackground({ color: '#FFFFFF', image: null }, 'slide'); setBgMenuOpen(false); }}>重置纯白</button></div></div></>}</div><div className="watermark-menu"><input ref={watermarkInputRef} className="hidden-input" type="file" accept="image/*" onChange={handleWatermarkFileChange} /><button type="button" className={`tool-button ${deckWatermark ? 'active' : ''}`} onClick={() => setWatermarkMenuOpen((v) => !v)} title="为整份 PPT 添加校徽或 Logo 水印">🏷 校徽/水印</button>{watermarkMenuOpen && <><div className="picker-backdrop" onClick={() => setWatermarkMenuOpen(false)} /><div className="watermark-pop"><div className="watermark-pop-title">整份 PPT 校徽 / 水印</div><div className="watermark-pos-grid"><button type="button" className={deckWatermark?.position === 'top-right' ? 'active' : ''} onClick={() => applyWatermark({ enabled: true, src: deckWatermark?.src ?? DEFAULT_SCHOOL_LOGO_URL, position: 'top-right', opacity: 0.9, auto_invert: true })}>右上角校徽</button><button type="button" className={deckWatermark?.position === 'bottom-left' ? 'active' : ''} onClick={() => applyWatermark({ enabled: true, src: deckWatermark?.src ?? DEFAULT_SCHOOL_LOGO_URL, position: 'bottom-left', opacity: 0.8, auto_invert: true })}>左下角页脚</button><button type="button" className={deckWatermark?.position === 'center' ? 'active' : ''} onClick={() => applyWatermark({ enabled: true, src: deckWatermark?.src ?? DEFAULT_SCHOOL_LOGO_URL, position: 'center', opacity: 0.14, auto_invert: true })}>居中淡水印</button><button type="button" className={!deckWatermark ? 'active' : ''} onClick={() => { applyWatermark(null); setWatermarkMenuOpen(false); }}>关闭水印</button></div><div className="watermark-actions"><button type="button" className="primary" onClick={() => { applyWatermark({ enabled: true, src: DEFAULT_SCHOOL_LOGO_URL, position: deckWatermark?.position ?? 'top-right', opacity: deckWatermark?.position === 'center' ? 0.14 : 0.9, auto_invert: true }); setWatermarkMenuOpen(false); }}>广州应科校徽</button><button type="button" onClick={() => watermarkInputRef.current?.click()}>上传图片</button></div></div></>}</div></div><div className="zoom-control"><button className="zoom-button" onClick={() => setZoom((value) => clamp(value - 10, 40, 160))} disabled={zoom <= 40} aria-label="缩小画布" title="缩小画布">−</button><button className="zoom-value" onClick={() => setZoom(72)} title="重置为 72%">{zoom}%</button><button className="zoom-button" onClick={() => setZoom((value) => clamp(value + 10, 40, 160))} disabled={zoom >= 160} aria-label="放大画布" title="放大画布">＋</button></div></div>
            <div className="canvas-area">
              <div className="canvas-stage-wrap" style={{ transform: `scale(${zoom / 100})` }}><div className={`canvas-stage ${selectMode ? 'is-selecting' : ''} ${editing && !selectMode ? 'is-editing' : ''}`} ref={stageRef} style={backgroundStyle(slide.background)} onPointerDown={selectMode ? startRegionSelect : editing ? () => setSelectedElementId(null) : undefined} onPointerMove={selectMode ? moveRegionSelect : editing ? moveDrag : undefined} onPointerUp={selectMode ? endRegionSelect : endDrag} onPointerLeave={endDrag}>
                {!editing && currentRichHtml
                  ? <RichSlideFrame html={currentRichHtml} />
                  : slide.elements.slice().sort((a, b) => (a.z_index ?? 0) - (b.z_index ?? 0)).map((element) => renderElement(element, slide, { selected: !selectMode && element.id === selectedElementId, interactive: editing && !selectMode, onPointerDown: startDrag }))}
                <WatermarkOverlay watermark={deckWatermark} bgColor={slide.background.color} />
                {selectMode && <div className="region-capture-layer" />}
                {regionRect && <div className="region-rect" style={{ left: `${regionRect.x * 100}%`, top: `${regionRect.y * 100}%`, width: `${regionRect.w * 100}%`, height: `${regionRect.h * 100}%` }} />}
                {!regionRect && regionHint && <div className="region-rect is-pinned" style={{ left: `${(regionHint.x / slide.width) * 100}%`, top: `${(regionHint.y / slide.height) * 100}%`, width: `${(regionHint.w / slide.width) * 100}%`, height: `${(regionHint.h / slide.height) * 100}%` }} />}
              </div><div className="canvas-meta"><span>16:9 · {slide.width.toFixed(3)} × {slide.height.toFixed(1)} in</span><span>页面 {deck.slides.findIndex((item) => item.id === slide.id) + 1} / {deck.slides.length}</span></div></div>
            </div>
            <div className="canvas-hint">{selectMode ? <><span>在画布上拖拽框选要修改的区域</span><span>·</span><span>完成后到右侧输入修改要求</span></> : highFidelityMode ? <><span className="hint-badge">高保真</span><span>PPTAgent 真实排版，视觉质量更高</span><span>·</span><span>为保证版式还原，此 Deck 不可逐元素编辑</span><span>·</span><span>修改请使用右侧 AI 助手</span></> : editing ? <><span className="hint-badge is-edit">可编辑</span><span>点击元素拖动位置</span><span>·</span><span>在右侧「元素编辑」修改文字与样式</span><span>·</span><span>Delete 删除</span></> : <><span>预览模式</span><span>·</span><span>切换到「可编辑」可直接调整元素</span><span>·</span><span>高保真版本质量更高，但生成后不可编辑</span></>}</div>
          </section>

          <aside className="right-dock">
            {editing && (
              <section className={`element-inspector ${inspectorOpen ? '' : 'is-collapsed'}`}>
                <input ref={imageInputRef} className="hidden-input" type="file" accept="image/*" onChange={handleImageFileChange} />
                <div className="inspector-head">
                  <div><span className="eyebrow">ELEMENT</span><strong>元素编辑</strong></div>
                  <button type="button" className="inspector-toggle" onClick={() => setInspectorOpen((value) => !value)} aria-expanded={inspectorOpen}>{inspectorOpen ? '收起' : '展开'}</button>
                </div>
                {inspectorOpen && (
                  <div className="inspector-body">
                    <div className="insert-actions">
                      <button type="button" onClick={addText}>T 文本</button>
                      <button type="button" onClick={addShape}>◇ 形状</button>
                      <button type="button" onClick={() => chooseImage()}>▧ 图片</button>
                    </div>
                    {!selectedElement ? (
                      <p className="inspector-empty">点击画布中的文本、形状或图片进行编辑；选中后按 Delete 可删除。</p>
                    ) : (
                      <div className="inspector-content">
                        {selectedElement.type === 'text' && (
                          <div className="inspector-section">
                            <div className="section-title">文本</div>
                            <label className="field"><span>内容</span><textarea value={selectedElement.text} onChange={(event) => updateElement(selectedElement.id, (item) => item.type === 'text' ? { ...item, text: event.target.value } : item)} /></label>
                            <div className="field-grid">
                              <NumberField label="字号" value={selectedElement.style?.font_size ?? 24} onChange={(value) => updateElement(selectedElement.id, (item) => item.type === 'text' ? { ...item, style: { ...item.style, font_size: value } } : item)} />
                              <label className="field compact-field"><span>颜色</span><input type="color" value={selectedElement.style?.color ?? '#111827'} onChange={(event) => updateElement(selectedElement.id, (item) => item.type === 'text' ? { ...item, style: { ...item.style, color: event.target.value } } : item)} /></label>
                            </div>
                            <div className="segmented">
                              <button type="button" className={selectedElement.style?.bold ? 'active' : ''} onClick={() => updateElement(selectedElement.id, (item) => item.type === 'text' ? { ...item, style: { ...item.style, bold: !item.style?.bold } } : item)}>粗体</button>
                              <button type="button" className={selectedElement.style?.italic ? 'active' : ''} onClick={() => updateElement(selectedElement.id, (item) => item.type === 'text' ? { ...item, style: { ...item.style, italic: !item.style?.italic } } : item)}>斜体</button>
                            </div>
                          </div>
                        )}
                        {selectedElement.type === 'shape' && (
                          <div className="inspector-section">
                            <div className="section-title">形状</div>
                            <label className="field"><span>类型</span><select value={selectedElement.shape ?? 'rect'} onChange={(event) => updateElement(selectedElement.id, (item) => item.type === 'shape' ? { ...item, shape: event.target.value as ShapeElement['shape'] } : item)}><option value="rect">矩形</option><option value="roundRect">圆角矩形</option><option value="ellipse">椭圆</option><option value="line">线条</option></select></label>
                            <div className="field-grid">
                              <label className="field compact-field"><span>填充</span><input type="color" value={selectedElement.fill?.color ?? '#E2E8F0'} onChange={(event) => updateElement(selectedElement.id, (item) => item.type === 'shape' ? { ...item, fill: { ...item.fill, color: event.target.value } } : item)} /></label>
                              <label className="field compact-field"><span>描边</span><input type="color" value={selectedElement.stroke?.color ?? '#94A3B8'} onChange={(event) => updateElement(selectedElement.id, (item) => item.type === 'shape' ? { ...item, stroke: { ...item.stroke, color: event.target.value } } : item)} /></label>
                            </div>
                          </div>
                        )}
                        {selectedElement.type === 'image' && (
                          <div className="inspector-section">
                            <div className="section-title">图片</div>
                            <button type="button" className="outline-button" onClick={() => chooseImage(selectedElement.id)}>替换图片</button>
                            <label className="field"><span>适应方式</span><select value={selectedElement.fit ?? 'contain'} onChange={(event) => updateElement(selectedElement.id, (item) => item.type === 'image' ? { ...item, fit: event.target.value as ImageElement['fit'] } : item)}><option value="contain">完整显示</option><option value="cover">铺满裁切</option><option value="stretch">拉伸填充</option></select></label>
                          </div>
                        )}
                        {(selectedElement.type === 'image' || selectedElement.type === 'shape') && (
                          <div className="inspector-section">
                            <div className="section-title">变换</div>
                            <div className="transform-actions">
                              <button type="button" onClick={() => scaleSelected(0.9)}>缩小</button>
                              <button type="button" onClick={() => scaleSelected(1.1)}>放大</button>
                              <button type="button" onClick={() => rotateSelected(-15)}>↶ 左转 15°</button>
                              <button type="button" onClick={() => rotateSelected(15)}>↷ 右转 15°</button>
                              <button type="button" className={selectedElement.flipX ? 'active' : ''} onClick={() => flipSelected('x')}>水平翻转</button>
                              <button type="button" className={selectedElement.flipY ? 'active' : ''} onClick={() => flipSelected('y')}>垂直翻转</button>
                            </div>
                            <div className="transform-angle">当前角度：{selectedElement.rotation ?? 0}°</div>
                          </div>
                        )}
                        <div className="inspector-section">
                          <button type="button" className="danger-button" onClick={() => deleteElement(selectedElement.id)}>删除元素</button>
                          <p className="muted-copy">也可以按 Delete 或 Backspace 删除。</p>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </section>
            )}
            <section className="agent-panel">
            <AgentThinkingCard busy={agentBusy} connection={agentConnection} activity={agentActivity} elapsedMs={agentElapsedMs} trace={agentTrace} variant="panel" />
            <div className="agent-messages" aria-live="polite">
              {agentMessages.map((message, index) => <div key={`${message.role}-${index}`} className={`agent-message ${message.role}`}><span className="agent-avatar">{message.role === 'agent' ? '✦' : '你'}</span><p>{message.text}</p></div>)}
              {streamingReply !== null && <div className="agent-message agent streaming"><span className="agent-avatar">✦</span><p>{streamingReply}<span className="stream-caret" /></p></div>}
              {pendingPlan && <AgentPlanCard plan={pendingPlan.plan} status={pendingPlan.status} busy={agentBusy} onConfirm={confirmAgentPlan} />}
            </div>
            <form className="agent-composer" onSubmit={submitAgent}>
              <div className="composer-options"><div className="agent-scope" role="group" aria-label="编辑范围">
                  <button type="button" className={agentScope === 'slide' ? 'active' : ''} onClick={() => setAgentScope('slide')} disabled={agentBusy}>仅当前页</button>
                  <button type="button" className={agentScope === 'deck' ? 'active' : ''} onClick={() => setAgentScope('deck')} disabled={agentBusy}>整份</button>
                </div><SkillPicker skills={availableSkills} value={selectedSkillName} onChange={setSelectedSkillName} disabled={agentBusy} autoLabel="自动技能" /></div>
              {agentAttachments.length > 0 && (
                <div className="attachment-chip-list">
                  {agentAttachments.map((item) => (
                    <div key={item.localId} className="attachment-chip">
                      <span>📎</span>
                      <span className="attachment-name">{item.name}</span>
                      <small>{item.uploading ? '上传中…' : formatFileSize(item.size)}</small>
                      {!item.uploading && !isImageAttachment(item) && <button type="button" onClick={() => void importAttachmentToKnowledgeBase(item)} title="把这份附件存入参考资料，之后创作会自动检索引用">＋ 资料</button>}
                      <button type="button" onClick={() => setAgentAttachments((current) => current.filter((x) => x.localId !== item.localId))} aria-label={`移除附件 ${item.name}`}>×</button>
                    </div>
                  ))}
                </div>
              )}
              {regionHint && <div className="attachment-chip region-chip"><span>⬚</span><span className="attachment-name">已圈选页面区域</span><small>{Math.round((regionHint.w / slide.width) * 100)}% 宽 × {Math.round((regionHint.h / slide.height) * 100)}% 高</small><button type="button" onClick={() => setRegionHint(null)} aria-label="清除圈选">×</button></div>}
              {selectedTemplateMeta && <div className="attachment-chip template-chip"><span>🎨</span><span className="attachment-name">{selectedTemplateMeta.name}</span><small>本次生成锁定该风格</small><button type="button" onClick={() => setSelectedTemplate(null)} aria-label="移除模板">×</button></div>}
              <div className="composer-textarea">
                <textarea ref={composerTextareaRef} value={agentPrompt} onChange={handleComposerChange} onKeyDown={handleAgentComposerKeyDown} onBlur={() => setMention(null)} placeholder="可以讨论方案、询问建议，或直接描述要修改的内容；@ 可引用模板或技能…" rows={4} aria-label="AI 指令" />
                {mention && <MentionMenu items={mentionItems} activeIndex={mention.index} onPick={applyMention} />}
              </div>
              <div className="agent-composer-footer"><div className="composer-tools"><button type="button" className="attachment-button" onClick={() => agentAttachmentInputRef.current?.click()}>📎 上传附件{agentAttachments.length > 0 ? ` (${agentAttachments.length})` : ''}</button><span>{agentBusy ? agentActivity : anyAttachmentUploading ? '正在上传附件…' : `${agentScope === 'slide' ? '当前页范围' : '整份范围'} · Enter 发送`}</span></div><button type="submit" disabled={agentSubmitDisabled}>{agentBusy ? '处理中…' : '发送'} <span>↗</span></button></div>
            </form>
            <div className="agent-suggestions"><span>试试：</span><button type="button" onClick={() => setAgentPrompt('把当前页面标题改得更有冲击力')}>优化标题</button><button type="button" onClick={() => setAgentPrompt('为这一页补充一个三点要点区块')}>补充内容</button></div>
            </section>
          </aside>
        </div>
        )}
        {!resourceSection && <footer className="bottom-status"><span className="online-dot" /> 本地编辑模式 · 生成状态：{formatStep(job)}<span className="footer-spacer" /><span>Deckly Canvas v0.1</span></footer>}
      </main>

      {versionsOpen && (
        <div className="versions-overlay" role="dialog" aria-modal="true" aria-label="版本历史" onClick={() => setVersionsOpen(false)}>
          <div className="versions-panel" onClick={(event) => event.stopPropagation()}>
            <div className="versions-head"><strong>版本历史</strong><button type="button" onClick={() => setVersionsOpen(false)} aria-label="关闭">×</button></div>
            <div className="versions-list">
              {versions.map((entry) => (
                <div key={entry.id} className="version-row">
                  <span className="version-badge">v{entry.version}</span>
                  <div className="version-meta"><strong>{entry.label}</strong><small>{entry.created_at ? new Date(entry.created_at).toLocaleString() : ''}</small></div>
                  <button type="button" onClick={() => void restoreVersion(entry)}>恢复此版本</button>
                </div>
              ))}
              {versions.length === 0 && <div className="resource-empty">加载中，或还没有版本记录（AI 生成/修改后会自动创建）。</div>}
            </div>
            <p className="muted-copy">恢复时当前内容会先自动存为新版本，可随时再恢复回来。</p>
          </div>
        </div>
      )}
      {modelSettingsOpen && <ModelSettingsModal onClose={() => setModelSettingsOpen(false)} />}
      {presenting && (
        <div className="presentation-overlay" role="dialog" aria-modal="true" aria-label="幻灯片播放">
          <div className="presentation-topbar">
            <span>{deck.title} · {presentIndex + 1} / {deck.slides.length}{autoPlay ? ' · 自动轮播中' : ''}</span>
            <button type="button" onClick={() => setPresenting(false)} aria-label="退出播放" title="退出播放（Esc）">×</button>
          </div>
          <div
            className="presentation-shell"
            onClick={() => setPresentIndex((index) => (index + 1) % deck.slides.length)}
            title="点击进入下一页"
          >
            <div className="presentation-frame" style={{ transform: `scale(${presentScale})` }}>
              <div key={presentIndex} className="slide-enter presentation-stage" style={backgroundStyle(presentationSlide.background)}>
                {slideRichHtml(presentationSlide)
                  ? <RichSlideFrame html={slideRichHtml(presentationSlide)!} />
                  : presentationSlide.elements.slice().sort((a, b) => (a.z_index ?? 0) - (b.z_index ?? 0)).map((element, index) => renderElement(element, presentationSlide, { entranceDelay: 120 + index * 90 }))}
                <WatermarkOverlay watermark={deckWatermark} bgColor={presentationSlide.background.color} />
              </div>
            </div>
          </div>
          <div className="presentation-controls">
            <button type="button" onClick={() => setPresentIndex((index) => Math.max(index - 1, 0))} disabled={presentIndex === 0} aria-label="上一页">‹</button>
            <span>{presentIndex + 1} / {deck.slides.length}</span>
            <button type="button" onClick={() => setPresentIndex((index) => Math.min(index + 1, deck.slides.length - 1))} disabled={presentIndex === deck.slides.length - 1} aria-label="下一页">›</button>
            <span className="present-divider" />
            <button type="button" className={autoPlay ? 'active' : ''} onClick={() => setAutoPlay((value) => !value)} title="按设定间隔自动轮播并循环">{autoPlay ? '⏸ 轮播中' : '▶ 自动轮播'}</button>
            <select className="present-interval" value={autoPlaySeconds} onChange={(event) => setAutoPlaySeconds(Number(event.target.value))} aria-label="轮播间隔">
              <option value={3}>3 秒</option>
              <option value={5}>5 秒</option>
              <option value={8}>8 秒</option>
              <option value={12}>12 秒</option>
            </select>
            <button type="button" className={bgmPlaying ? 'active' : ''} onClick={toggleBgm} title={bgmName ? '播放 / 暂停背景音乐' : '添加背景音乐'}>🎵</button>
            {bgmName && <span className="bgm-name" title={bgmName}>{bgmName}</span>}
            <input ref={bgmInputRef} type="file" accept="audio/*" onChange={handleBgmFileChange} hidden />
          </div>
        </div>
      )}
    </div>
  );
}

export default App;

