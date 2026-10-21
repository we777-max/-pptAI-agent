import { useEffect, useMemo, useRef, useState, type ChangeEvent, type CSSProperties, type FormEvent, type PointerEvent } from 'react';
import type { DeckIR, Frame, Job, ShapeElement, SlideElement, SlideIR, TextElement } from './types';
import type { ImageElement } from './types';
import { confirmAgentRun, createAgentSession, createDeck, createProject, deckDownloadUrl, generateDeck, sendAgentMessage, streamAgentEvents, updateDeck, uploadAttachment, waitForJob } from './api';
import type { AgentEvent, AgentPlan } from './api';

const PROJECT_STORAGE_KEY = 'ppt-agent-project-id';
const DECK_STORAGE_KEY = 'ppt-agent-local-deck';
const SERVER_PROJECT_STORAGE_KEY = 'ppt-agent-server-project-id';
const HISTORY_STORAGE_KEY = 'ppt-agent-history';

// 播放视图沿用编辑画布的 830px 基准宽度，元素字号与位置无需重新换算。
const PRESENT_BASE_WIDTH = 830;
const PRESENT_BASE_HEIGHT = (PRESENT_BASE_WIDTH * 9) / 16;

type AgentMessage = { role: 'user' | 'agent'; text: string };
type AgentAttachment = { id?: string; name: string; size: number; type: string; uploading?: boolean };
type AgentScope = 'slide' | 'deck';
type PendingPlan = { runId: string; plan: AgentPlan; after: number; status: 'pending' | 'generating' };
type HistoryEntry = { id: string; title: string; deck: DeckIR; savedAt: string };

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

function deckHasElements(deck: DeckIR): boolean {
  return deck.slides.some((item) => item.elements.length > 0);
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

const MAX_STORED_IMAGE_BYTES = 1.2 * 1024 * 1024;

type ImageAsset = { src: string; width: number; height: number };

// localStorage 只有几 MB，插入的图片先按最大边长缩放再存，避免配额溢出。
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

function renderElement(element: SlideElement, slide: SlideIR, selected: boolean, onPointerDown: (event: PointerEvent<HTMLDivElement>, element: SlideElement) => void) {
  const baseStyle = elementStyle(element, slide);
  const className = `canvas-element ${selected ? 'is-selected' : ''}`;
  if (element.type === 'text') {
    const style = element.style ?? {};
    return (
      <div
        key={element.id}
        className={`${className} text-element`}
        style={{ ...baseStyle, color: style.color ?? '#111827', textAlign: style.align ?? 'left', fontWeight: style.bold ? 700 : 400, fontStyle: style.italic ? 'italic' : 'normal', fontSize: `${Math.max(11, (style.font_size ?? 24) * 0.66)}px`, fontFamily: style.font_family ?? 'Aptos' }}
        onPointerDown={(event) => onPointerDown(event, element)}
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
    return <div key={element.id} className={`${className} shape-element`} style={shapeStyle} onPointerDown={(event) => onPointerDown(event, element)} />;
  }
  return (
    <div key={element.id} className={`${className} image-element`} style={baseStyle} onPointerDown={(event) => onPointerDown(event, element)}>
      <img src={element.src} alt="" draggable={false} style={{ objectFit: element.fit === 'stretch' ? 'fill' : element.fit ?? 'contain' }} />
    </div>
  );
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
  const [projectId, setProjectId] = useState<string>(() => localProjectId());
  const [history, setHistory] = useState<HistoryEntry[]>(() => loadHistory());
  const [selectedSlideId, setSelectedSlideId] = useState('slide-1');
  const [selectedElementId, setSelectedElementId] = useState<string | null>('title');
  const [propertiesOpen, setPropertiesOpen] = useState(true);
  const [rightTab, setRightTab] = useState<'properties' | 'agent'>('properties');
  const [presenting, setPresenting] = useState(false);
  const [presentIndex, setPresentIndex] = useState(0);
  const [presentScale, setPresentScale] = useState(1);
  const [zoom, setZoom] = useState(72);
  const [agentPrompt, setAgentPrompt] = useState('');
  const [agentAttachment, setAgentAttachment] = useState<AgentAttachment | null>(null);
  const [agentScope, setAgentScope] = useState<AgentScope>('deck');
  const [agentMessages, setAgentMessages] = useState<AgentMessage[]>([
    { role: 'agent', text: '你好，我是你的 PPT Agent。告诉我想修改哪一页或哪个元素。' },
  ]);
  const [agentBusy, setAgentBusy] = useState(false);
  const [pendingPlan, setPendingPlan] = useState<PendingPlan | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [generating, setGenerating] = useState(false);
  const [message, setMessage] = useState('本地编辑模式 · 自动保存');
  const agentRunRef = useRef(0);
  const dragRef = useRef<{ id: string; startX: number; startY: number; frame: Frame } | null>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const imageInputRef = useRef<HTMLInputElement>(null);
  const backgroundInputRef = useRef<HTMLInputElement>(null);
  const agentAttachmentInputRef = useRef<HTMLInputElement>(null);
  const replaceImageTargetRef = useRef<string | null>(null);
  const serverDeckIdRef = useRef<string | null>(null);
  const agentSessionIdRef = useRef<string | null>(null);

  useEffect(() => {
    try {
      window.localStorage.setItem(DECK_STORAGE_KEY, JSON.stringify(deck));
    } catch {
      setMessage('本地存储空间不足 · 图片可能无法持久保存');
    }
  }, [deck]);

  useEffect(() => {
    window.localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(history.slice(0, 12)));
  }, [history]);

  const slide = useMemo(() => deck.slides.find((item) => item.id === selectedSlideId) ?? deck.slides[0], [deck.slides, selectedSlideId]);
  const selectedElement = slide?.elements.find((item) => item.id === selectedElementId) ?? null;
  const presentationSlide = deck.slides[presentIndex] ?? deck.slides[0];
  const agentSubmitDisabled = (!agentPrompt.trim() && !agentAttachment) || agentBusy || Boolean(agentAttachment?.uploading);

  useEffect(() => {
    if (!presenting) return;
    function updateScale() {
      // 铺满整个视口：按较大比例缩放，超出部分居中裁切。
      const scale = Math.max(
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
    return () => { document.body.style.overflow = previousOverflow; };
  }, [presenting]);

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

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (presenting) return;
      const target = event.target;
      if (target instanceof HTMLElement && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable || target.closest('.slide-card'))) return;
      if (event.key === 'Escape') {
        setSelectedElementId(null);
        return;
      }
      if ((event.key === 'Delete' || event.key === 'Backspace') && selectedElementId) {
        event.preventDefault();
        deleteElement(selectedElementId);
      }
    }
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [presenting, selectedElementId, slide.id]);

  function updateDeckTitle(title: string) {
    setDeck((current) => ({ ...current, title }));
  }

  function updateSlide(patch: Partial<SlideIR>) {
    setDeck((current) => ({ ...current, slides: current.slides.map((item) => item.id === slide.id ? { ...item, ...patch } : item) }));
  }

  function updateElement(id: string, updater: (element: SlideElement) => SlideElement) {
    setDeck((current) => ({ ...current, slides: current.slides.map((item) => item.id === slide.id ? { ...item, elements: item.elements.map((element) => element.id === id ? updater(element) : element) } : item) }));
  }

  function addText() {
    const element: TextElement = { type: 'text', id: `text-${Date.now()}`, frame: { x: 1.2, y: 3, w: 5.5, h: 0.7 }, text: '双击编辑这段文字', style: { font_size: 18, color: '#334155' }, z_index: 4 };
    updateSlide({ elements: [...slide.elements, element] });
    setSelectedElementId(element.id);
    setPropertiesOpen(true);
    setRightTab('properties');
  }

  function addShape() {
    const element: ShapeElement = { type: 'shape', id: `shape-${Date.now()}`, shape: 'roundRect', frame: { x: 6.8, y: 3.2, w: 3.5, h: 1.6 }, fill: { color: '#EEF2FF' }, stroke: { color: '#C7D2FE', width: 1 }, z_index: 1 };
    updateSlide({ elements: [...slide.elements, element] });
    setSelectedElementId(element.id);
    setPropertiesOpen(true);
    setRightTab('properties');
  }

  function deleteElement(id: string) {
    setDeck((current) => ({
      ...current,
      slides: current.slides.map((item) => item.id === slide.id ? { ...item, elements: item.elements.filter((element) => element.id !== id) } : item),
    }));
    setSelectedElementId(null);
    setMessage('已删除元素（不可撤销）');
  }

  function deleteSlide(slideId: string) {
    if (deck.slides.length <= 1) {
      setMessage('至少保留一个页面');
      return;
    }
    const index = deck.slides.findIndex((item) => item.id === slideId);
    const remaining = deck.slides.filter((item) => item.id !== slideId);
    setDeck((current) => ({ ...current, slides: current.slides.filter((item) => item.id !== slideId) }));
    if (slideId === selectedSlideId) {
      const next = remaining[Math.min(Math.max(index, 0), remaining.length - 1)];
      setSelectedSlideId(next.id);
      setSelectedElementId(next.elements[0]?.id ?? null);
    }
    setMessage('已删除页面');
  }

  function startPresentation() {
    const index = deck.slides.findIndex((item) => item.id === slide.id);
    setPresentIndex(index >= 0 ? index : 0);
    setPresenting(true);
  }

  function chooseImage(targetId: string | null = null) {
    replaceImageTargetRef.current = targetId;
    imageInputRef.current?.click();
  }

  async function handleAgentAttachmentChange(event: ChangeEvent<HTMLInputElement>) {
    const input = event.currentTarget;
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    setAgentAttachment({ name: file.name, size: file.size, type: file.type, uploading: true });
    setMessage(`正在上传并解析附件：${file.name}`);
    try {
      const uploaded = await uploadAttachment(file);
      // 用户可能在上传过程中移除了附件；只有仍处于上传中的同一文件才落库。
      setAgentAttachment((current) => current?.uploading && current.name === file.name
        ? { id: uploaded.id, name: uploaded.name, size: uploaded.size, type: uploaded.content_type, uploading: false }
        : current);
      setMessage(uploaded.preview ? `附件已解析：${uploaded.name}` : `附件已上传，但未提取到文本：${uploaded.name}`);
    } catch (error) {
      // 后端不可用时仍保留文件名，提交流程会走本地演示模式。
      setAgentAttachment((current) => current?.uploading && current.name === file.name
        ? { name: file.name, size: file.size, type: file.type, uploading: false }
        : current);
      setMessage(error instanceof Error ? `附件上传失败：${error.message}` : '附件上传失败');
    }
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
          setMessage('图片已替换并保存到本地');
          return;
        }
        // 按原图比例给一个居中的初始框，避免固定 4.8×2.8 导致图片被压缩或留白。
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
        setPropertiesOpen(true);
        setRightTab('properties');
        setMessage('图片已插入画布');
      })
      .catch((error) => setMessage(error instanceof Error ? error.message : '图片读取失败'));
  }

  function chooseBackgroundImage() {
    backgroundInputRef.current?.click();
  }

  function handleBackgroundFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    if (!file.type.startsWith('image/')) {
      setMessage('请选择图片文件');
      return;
    }
    void readImageFile(file, 1920)
      .then((asset) => {
        updateSlide({ background: { ...slide.background, image: asset.src, fit: slide.background.fit ?? 'contain' } });
        setPropertiesOpen(true);
        setRightTab('properties');
        setMessage('页面背景已更新 · 可在下方切换完整显示或铺满裁切');
      })
      .catch((error) => setMessage(error instanceof Error ? error.message : '背景图读取失败'));
  }

  function removeBackgroundImage() {
    updateSlide({ background: { ...slide.background, image: undefined } });
    setMessage('已移除背景图');
  }

  function addSlide() {
    const next: SlideIR = { id: `slide-${Date.now()}`, width: 13.333, height: 7.5, background: { color: '#FFFFFF' }, elements: [] };
    setDeck((current) => ({ ...current, slides: [...current.slides, next] }));
    setSelectedSlideId(next.id);
    setSelectedElementId(null);
  }

  function startDrag(event: PointerEvent<HTMLDivElement>, element: SlideElement) {
    event.stopPropagation();
    setSelectedElementId(element.id);
    setPropertiesOpen(true);
    setRightTab('properties');
    dragRef.current = { id: element.id, startX: event.clientX, startY: event.clientY, frame: { ...element.frame } };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function moveDrag(event: PointerEvent<HTMLDivElement>) {
    if (!dragRef.current || !stageRef.current) return;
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
    if (!selectedElement || (selectedElement.type !== 'image' && selectedElement.type !== 'shape')) return;
    const nextW = clamp(selectedElement.frame.w * factor, 0.25, slide.width);
    const nextH = clamp(selectedElement.frame.h * factor, 0.25, slide.height);
    const nextX = clamp(selectedElement.frame.x - (nextW - selectedElement.frame.w) / 2, 0, slide.width - nextW);
    const nextY = clamp(selectedElement.frame.y - (nextH - selectedElement.frame.h) / 2, 0, slide.height - nextH);
    updateElement(selectedElement.id, (element) => ({ ...element, frame: { x: nextX, y: nextY, w: nextW, h: nextH } }));
  }

  function flipSelected(axis: 'x' | 'y') {
    if (!selectedElement || (selectedElement.type !== 'image' && selectedElement.type !== 'shape')) return;
    updateElement(selectedElement.id, (element) => {
      if (element.type === 'image' || element.type === 'shape') {
        return axis === 'x' ? { ...element, flipX: !element.flipX } : { ...element, flipY: !element.flipY };
      }
      return element;
    });
  }

  function rotateSelected(degrees: number) {
    if (!selectedElement || (selectedElement.type !== 'image' && selectedElement.type !== 'shape')) return;
    updateElement(selectedElement.id, (element) => {
      if (element.type === 'image' || element.type === 'shape') {
        const current = element.rotation ?? 0;
        return { ...element, rotation: (current + degrees + 360) % 360 };
      }
      return element;
    });
  }

  function exportDesign() {
    if (generating) return;
    setGenerating(true);
    const blob = new Blob([JSON.stringify(deck, null, 2)], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `${deck.title || 'deck'}.json`;
    link.click();
    URL.revokeObjectURL(url);
    setJob({ id: `local-${Date.now()}`, deck_id: deck.deck_id, status: 'completed', current_step: 'local_export' });
    setMessage('设计稿已下载 · 修改已保存在本地');
    setGenerating(false);
  }

  async function saveCurrentDeck() {
    if (!serverDeckIdRef.current) {
      setMessage('修改已保存在本地画布');
      return;
    }
    try {
      await updateDeck(serverDeckIdRef.current, { title: deck.title, ir: deck });
      setMessage('已同步到后端项目');
    } catch {
      setMessage('后端暂不可用 · 修改仍已保存在本地');
    }
  }

  function newPresentation() {
    agentRunRef.current += 1;
    if (serverDeckIdRef.current) {
      void updateDeck(serverDeckIdRef.current, { title: deck.title, ir: deck }).catch(() => undefined);
    }
    if (deckHasElements(deck)) {
      const archived: HistoryEntry = { id: deck.deck_id, title: deck.title || '未命名演示文稿', deck, savedAt: new Date().toISOString() };
      setHistory((items) => [archived, ...items.filter((item) => item.id !== archived.id)].slice(0, 12));
    }
    const freshDeck = makeBlankDeck();
    setDeck({ ...freshDeck, deck_id: `deck-${Date.now()}` });
    setWorkspaceMode('start');
    setSelectedSlideId('slide-1');
    setSelectedElementId(null);
    setJob(null);
    setAgentBusy(false);
    setPendingPlan(null);
    setAgentPrompt('');
    setAgentAttachment(null);
    setAgentScope('deck');
    setAgentMessages([{ role: 'agent', text: '新的空白画布已准备好。告诉我你想生成什么。' }]);
    setMessage('空白画布已准备好 · 等待 Agent');
    serverDeckIdRef.current = null;
    agentSessionIdRef.current = null;
  }

  function restoreHistory(entry: HistoryEntry) {
    agentRunRef.current += 1;
    setDeck(entry.deck);
    setWorkspaceMode('editor');
    setSelectedSlideId(entry.deck.slides[0]?.id ?? 'slide-1');
    setSelectedElementId(entry.deck.slides[0]?.elements[0]?.id ?? null);
    setJob(null);
    setPendingPlan(null);
    setAgentScope('slide');
    setMessage(`已恢复历史项目：${entry.title}`);
    serverDeckIdRef.current = null;
    agentSessionIdRef.current = null;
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
    setMessage('正在渲染当前画布为 PPTX…');
    try {
      const { deckId } = await ensureServerDeck();
      const queued = await generateDeck(deckId);
      const completed = await waitForJob(queued.id);
      if (completed.status !== 'completed') {
        throw new Error(completed.error || 'PPTX 渲染失败');
      }
      setJob(completed);
      const link = document.createElement('a');
      link.href = deckDownloadUrl(deckId);
      link.download = `${deck.title || 'presentation'}.pptx`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setMessage('PPTX 已生成，可在浏览器下载中查看');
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
      setAgentMessages((messages) => messages.length && messages[messages.length - 1].role === 'agent' ? [...messages.slice(0, -1), { role: 'agent', text: progress }] : [...messages, { role: 'agent', text: progress }]);
      setMessage(progress);
    }
    if (event.event_type === 'plan.proposed') {
      const plan = event.payload.plan as AgentPlan | undefined;
      if (plan && Array.isArray(plan.slides) && plan.slides.length > 0) {
        setPendingPlan({ runId, plan, after: event.sequence, status: 'pending' });
        setWorkspaceMode('editor');
        setRightTab('agent');
        setPropertiesOpen(true);
        setAgentMessages((messages) => messages.length && messages[messages.length - 1].role === 'agent'
          ? [...messages.slice(0, -1), { role: 'agent', text: '方案已生成，请先确认，再生成 PPT。' }]
          : [...messages, { role: 'agent', text: '方案已生成，请先确认，再生成 PPT。' }]);
        setMessage('方案已生成 · 等待确认');
      }
    }
    if (event.event_type === 'deck.ir_updated' && event.payload.ir) {
      const updatedDeck = event.payload.ir as DeckIR;
      const eventTarget = typeof event.payload.target_slide_id === 'string' ? event.payload.target_slide_id : targetSlideId;
      const nextSlide = updatedDeck.slides.find((item) => item.id === eventTarget)
        ?? updatedDeck.slides.find((item) => item.id === slide.id)
        ?? updatedDeck.slides[0];
      onIrApplied();
      setDeck(updatedDeck);
      setWorkspaceMode('editor');
      if (nextSlide) {
        setSelectedSlideId(nextSlide.id);
        setSelectedElementId(nextSlide.elements[0]?.id ?? null);
      }
    }
    if (event.event_type === 'run.failed') {
      throw new Error(String(event.payload.error || 'Agent 运行失败'));
    }
  }

  async function confirmAgentPlan() {
    if (!pendingPlan || pendingPlan.status === 'generating' || agentBusy) return;
    const plan = pendingPlan;
    const generationId = agentRunRef.current + 1;
    let appliedIr = false;
    agentRunRef.current = generationId;
    setPendingPlan({ ...plan, status: 'generating' });
    setAgentBusy(true);
    setMessage('正在按方案生成 PPT…');
    setAgentMessages((messages) => [...messages, { role: 'agent', text: '方案已确认，正在排布页面并渲染 PPT…' }]);
    try {
      const run = await confirmAgentRun(plan.runId);
      const completed = await streamAgentEvents(
        run.id,
        (event) => handleAgentEvent(event, generationId, run.id, null, () => { appliedIr = true; }),
        { after: plan.after },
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
      if (agentRunRef.current === generationId) setAgentBusy(false);
    }
  }

  async function submitAgent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const prompt = agentPrompt.trim();
    if ((!prompt && !agentAttachment) || agentBusy || agentAttachment?.uploading) return;
    const attachment = agentAttachment;
    const wasCreating = workspaceMode === 'start';
    const requestText = prompt || '请根据这个附件生成一份演示文稿';
    const targetSlideId = !wasCreating && agentScope === 'slide' ? slide.id : null;
    const scopeLabel = wasCreating ? '' : targetSlideId ? '（仅当前页）' : '（整份）';
    const userMessage = `${requestText}${scopeLabel}${attachment ? `\n📎 ${attachment.name}` : ''}`;
    const runId = agentRunRef.current + 1;
    let appliedIr = false;
    agentRunRef.current = runId;
    setPendingPlan(null);
    setRightTab('agent');
    setPropertiesOpen(true);
    if (wasCreating) {
      // 首次对话立即进入画布：先展示空白画布，方案生成后再在右侧确认。
      setWorkspaceMode('editor');
      setSelectedSlideId(deck.slides[0]?.id ?? 'slide-1');
      setSelectedElementId(null);
    }
    setAgentBusy(true);
    setAgentMessages((messages) => [...messages, { role: 'user', text: userMessage }, { role: 'agent', text: attachment ? `正在读取附件「${attachment.name}」并整理${wasCreating ? '方案' : targetSlideId ? '当前页修改' : '整份演示文稿'}…` : `正在分析需求并整理${wasCreating ? '方案' : targetSlideId ? '当前页修改' : '整份演示文稿'}…` }]);
    setAgentPrompt('');
    setAgentAttachment(null);
    setMessage(wasCreating ? 'Agent 正在整理方案…' : 'Agent 正在生成画布内容…');

    try {
      const { projectId: serverProjectId, deckId: serverDeckId } = await ensureServerDeck();
      if (!agentSessionIdRef.current) {
        const createdSession = await createAgentSession(serverProjectId, serverDeckId);
        agentSessionIdRef.current = createdSession.id;
      }
      const sessionId = agentSessionIdRef.current;
      if (!sessionId) throw new Error('Agent 会话未创建');
      const run = await sendAgentMessage(
        sessionId,
        requestText,
        attachment ? [{ id: attachment.id, name: attachment.name, size: attachment.size, content_type: attachment.type || 'application/octet-stream' }] : [],
        targetSlideId,
      );
      const completed = await streamAgentEvents(
        run.id,
        (event) => handleAgentEvent(event, runId, run.id, targetSlideId, () => { appliedIr = true; }),
      );
      if (completed.status === 'awaiting_confirmation') {
        setMessage('方案已生成 · 等待确认');
        return;
      }
      setJob({ id: completed.id, deck_id: completed.deck_id, status: completed.status, current_step: completed.current_step, error: completed.error });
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
      // The local fallback keeps the canvas usable when the optional backend is not running.
      setPendingPlan(null);
      const fallbackSlideId = targetSlideId ?? slide.id;
      const elements = makeLocalAgentElements(requestText);
      setDeck((current) => ({ ...current, slides: current.slides.map((item) => item.id === fallbackSlideId ? { ...item, elements, notes: `Generated locally from: ${requestText}${attachment ? `\nAttachment: ${attachment.name}` : ''}` } : item) }));
      setWorkspaceMode('editor');
      setSelectedSlideId(fallbackSlideId);
      setSelectedElementId(elements[0]?.id ?? null);
      setJob({ id: `local-${Date.now()}`, deck_id: deck.deck_id, status: 'completed', current_step: 'local_render' });
      setAgentMessages((messages) => [...messages, { role: 'agent', text: `后端暂不可用，已使用本地演示模式生成。${error instanceof Error ? `（${error.message}）` : ''}` }]);
      setMessage('本地演示模式 · 启动后端后可使用真实 Agent');
    } finally {
      if (agentRunRef.current === runId) setAgentBusy(false);
    }
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark">D</div><div><strong>Deckly</strong><span>PPT Agent</span></div></div>
        <button className="new-ppt-button" onClick={newPresentation}><span>＋</span>新建 PPT</button>
        <nav className="main-nav"><button className="nav-item"><span>✦</span>灵感库</button><button className="nav-item"><span>◫</span>品牌资产</button><button className="nav-item"><span>◇</span>技能插件</button></nav>
        <div className="sidebar-label">历史项目</div>
        {history.length === 0 ? <div className="project-card"><span className="project-dot" /><div><strong>Canvas Workspace</strong><small>{projectId ? `ID ${projectId.slice(0, 8)}` : '未连接'}</small></div></div> : history.map((entry) => (
          <button key={entry.id} className="project-card history-project-card" onClick={() => restoreHistory(entry)} title="恢复这个历史项目">
            <span className="project-dot" /><div><strong>{entry.title}</strong><small>{new Date(entry.savedAt).toLocaleString()}</small></div>
          </button>
        ))}
        <div className="sidebar-footer"><span className="avatar">魏</span><div><strong>创作者</strong><small>个人工作区</small></div><span className="more">•••</span></div>
      </aside>

      <main className="workspace">
        <header className="topbar">
          <div className="breadcrumbs"><span>画布工作台</span>{workspaceMode === 'editor' && <><b>/</b><input value={deck.title} onChange={(event) => updateDeckTitle(event.target.value)} aria-label="Deck title" /></>}</div>
          {workspaceMode === 'start' ? <div className="top-actions"><span className="local-mode">AI 创作模式</span></div> : <div className="top-actions"><span className={`status-dot ${job?.status === 'completed' ? 'success' : ''}`} /><span className="save-state">{message}</span><span className="local-mode">{serverDeckIdRef.current ? '已连接 Agent' : '本地模式'}</span><button className="ghost-button" onClick={exportPptx} disabled={generating}>{generating ? '渲染中…' : '导出 PPTX'}</button><button className="ghost-button" onClick={saveCurrentDeck}>保存</button><button className="primary-button" onClick={exportDesign} disabled={generating}>{generating ? '导出中…' : '导出 JSON'}<span>↓</span></button></div>}
        </header>
        <input ref={agentAttachmentInputRef} className="hidden-input" type="file" accept=".pdf,.docx,.pptx,.txt,.md,.markdown,.csv,.json" onChange={handleAgentAttachmentChange} />

        {workspaceMode === 'start' ? (
          <section className="creation-screen">
            <div className="creation-hero">
              <div className="creation-mark">✦</div>
              <span className="eyebrow">DECKLY PPT AGENT</span>
              <h1>从一个想法开始你的演示文稿</h1>
              <p>告诉我主题、受众和风格，Agent 会生成一份可继续编辑的 PPT。</p>
            </div>
            <form className="creation-composer" onSubmit={submitAgent}>
              {agentAttachment && <div className="attachment-chip"><span>📎</span><span className="attachment-name">{agentAttachment.name}</span><small>{agentAttachment.uploading ? '上传中…' : formatFileSize(agentAttachment.size)}</small><button type="button" onClick={() => setAgentAttachment(null)} aria-label="移除附件">×</button></div>}
              <textarea value={agentPrompt} onChange={(event) => setAgentPrompt(event.target.value)} placeholder="输入你想创作的内容，例如：为 AI 产品做一份 5 页发布会 PPT…" rows={5} aria-label="开始创作" />
              <div className="creation-composer-footer"><div className="composer-tools"><button type="button" className="attachment-button" onClick={() => agentAttachmentInputRef.current?.click()}>📎 上传附件</button><span>{agentBusy ? 'Agent 正在整理方案…' : agentAttachment?.uploading ? '正在上传并解析附件…' : '描述主题、页数、风格和受众'}</span></div><button type="submit" disabled={agentSubmitDisabled}>{agentBusy ? '处理中…' : '生成方案'} <span>↗</span></button></div>
            </form>
            <div className="creation-suggestions"><span>试试：</span><button type="button" onClick={() => setAgentPrompt('为 AI 产品做一份 5 页发布会 PPT')}>产品发布会</button><button type="button" onClick={() => setAgentPrompt('制作一份简洁的季度业务复盘 PPT')}>季度复盘</button><button type="button" onClick={() => setAgentPrompt('做一份面向投资人的创业项目介绍 PPT')}>项目介绍</button></div>
            {pendingPlan && <AgentPlanCard plan={pendingPlan.plan} status={pendingPlan.status} busy={agentBusy} onConfirm={confirmAgentPlan} />}
            {agentBusy && <div className="creation-progress"><span className="progress-dot" />{pendingPlan ? '正在按方案生成 PPT，完成后会自动打开画布…' : '正在整理内容方案，确认后才会生成 PPT…'}</div>}
          </section>
        ) : (
        <div className={`editor-layout ${propertiesOpen ? 'with-dock' : ''}`}>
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
                  onClick={() => { setSelectedSlideId(item.id); setSelectedElementId(item.elements[0]?.id ?? null); setPropertiesOpen(true); setRightTab('properties'); }}
                  onKeyDown={(event) => {
                    if (event.target !== event.currentTarget) return;
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      event.stopPropagation();
                      setSelectedSlideId(item.id);
                      setSelectedElementId(item.elements[0]?.id ?? null);
                      setPropertiesOpen(true);
                      setRightTab('properties');
                    }
                    if (event.key === 'Delete' && deck.slides.length > 1) {
                      event.preventDefault();
                      event.stopPropagation();
                      deleteSlide(item.id);
                    }
                  }}
                >
                  <button type="button" className="slide-delete" title="删除页面" aria-label={`删除页面 ${index + 1}`} onClick={(event) => { event.stopPropagation(); deleteSlide(item.id); }}>×</button>
                  <div className="slide-number">{String(index + 1).padStart(2, '0')}</div>
                  <div className="thumbnail" style={backgroundStyle(item.background)}>
                    {item.elements.map((element) => <div key={element.id} className={`thumb-element ${element.type}`} style={elementStyle(element, item)} />)}
                  </div>
                  <span className="slide-name">{index === 0 ? '封面' : `页面 ${index + 1}`}</span>
                </div>
              ))}
            </div>
            <button className="add-slide-button" onClick={addSlide}>＋ 添加页面</button>
          </section>

          <section className="canvas-panel">
            <div className="canvas-toolbar"><div className="toolbar-group"><button className={`tool-button ${propertiesOpen ? 'active' : ''}`} onClick={() => setPropertiesOpen((value) => !value)} aria-expanded={propertiesOpen} title={propertiesOpen ? '收起右侧面板' : '展开右侧面板'}>侧栏⌄</button></div><div className="zoom-control"><button className="zoom-button" onClick={() => setZoom((value) => clamp(value - 10, 40, 160))} disabled={zoom <= 40} aria-label="缩小画布" title="缩小画布">−</button><button className="zoom-value" onClick={() => setZoom(72)} title="重置为 72%">{zoom}%</button><button className="zoom-button" onClick={() => setZoom((value) => clamp(value + 10, 40, 160))} disabled={zoom >= 160} aria-label="放大画布" title="放大画布">＋</button></div></div>
            <div className="canvas-area">
              <div className="canvas-stage-wrap" style={{ transform: `scale(${zoom / 100})` }}><div className="canvas-stage" ref={stageRef} style={backgroundStyle(slide.background)} onPointerDown={() => setSelectedElementId(null)} onPointerMove={moveDrag} onPointerUp={endDrag} onPointerLeave={endDrag}>
                {slide.elements.slice().sort((a, b) => (a.z_index ?? 0) - (b.z_index ?? 0)).map((element) => renderElement(element, slide, element.id === selectedElementId, startDrag))}
              </div><div className="canvas-meta"><span>16:9 · {slide.width.toFixed(3)} × {slide.height.toFixed(1)} in</span><span>页面 {deck.slides.findIndex((item) => item.id === slide.id) + 1} / {deck.slides.length}</span></div></div>
            </div>
            <div className="canvas-hint"><span>拖动元素调整位置</span><span>·</span><span>选中后在右侧编辑属性</span><span>·</span><span>Delete 删除选中元素</span></div>
          </section>

          <aside className={`right-dock ${propertiesOpen ? '' : 'is-hidden'}`}>
            <div className="dock-tabs" role="tablist" aria-label="右侧面板">
              <button type="button" role="tab" aria-selected={rightTab === 'properties'} className={rightTab === 'properties' ? 'active' : ''} onClick={() => setRightTab('properties')}>属性</button>
              <button type="button" role="tab" aria-selected={rightTab === 'agent'} className={rightTab === 'agent' ? 'active' : ''} onClick={() => setRightTab('agent')}>AI 助手</button>
              <button type="button" className="dock-collapse" onClick={() => setPropertiesOpen(false)} title="收起右侧面板" aria-label="收起右侧面板">×</button>
            </div>
            <section className={`agent-panel ${rightTab === 'agent' ? '' : 'is-hidden'}`}>
            <div className="agent-messages" aria-live="polite">
              {agentMessages.map((message, index) => <div key={`${message.role}-${index}`} className={`agent-message ${message.role}`}><span className="agent-avatar">{message.role === 'agent' ? '✦' : '你'}</span><p>{message.text}</p></div>)}
              {pendingPlan && <AgentPlanCard plan={pendingPlan.plan} status={pendingPlan.status} busy={agentBusy} onConfirm={confirmAgentPlan} />}
            </div>
            <form className="agent-composer" onSubmit={submitAgent}>
              <div className="agent-scope" role="group" aria-label="编辑范围">
                <button type="button" className={agentScope === 'slide' ? 'active' : ''} onClick={() => setAgentScope('slide')} disabled={agentBusy}>仅当前页</button>
                <button type="button" className={agentScope === 'deck' ? 'active' : ''} onClick={() => setAgentScope('deck')} disabled={agentBusy}>整份</button>
              </div>
              {agentAttachment && <div className="attachment-chip"><span>📎</span><span className="attachment-name">{agentAttachment.name}</span><small>{agentAttachment.uploading ? '上传中…' : formatFileSize(agentAttachment.size)}</small><button type="button" onClick={() => setAgentAttachment(null)} aria-label="移除附件">×</button></div>}
              <textarea value={agentPrompt} onChange={(event) => setAgentPrompt(event.target.value)} placeholder="描述你想生成或修改的内容…" rows={4} aria-label="AI 指令" />
              <div className="agent-composer-footer"><div className="composer-tools"><button type="button" className="attachment-button" onClick={() => agentAttachmentInputRef.current?.click()}>📎 上传附件</button><span>{agentBusy ? '正在生成…' : agentAttachment?.uploading ? '正在上传附件…' : agentScope === 'slide' ? '仅修改当前页' : '重写整份演示文稿'}</span></div><button type="submit" disabled={agentSubmitDisabled}>{agentBusy ? '生成中…' : '发送'} <span>↗</span></button></div>
            </form>
            <div className="agent-suggestions"><span>试试：</span><button type="button" onClick={() => setAgentPrompt('把当前页面标题改得更有冲击力')}>优化标题</button><button type="button" onClick={() => setAgentPrompt('为这一页补充一个三点要点区块')}>补充内容</button></div>
            </section>

            <section className={`inspector-panel properties-tray ${rightTab === 'properties' ? '' : 'is-hidden'}`}>
            <input ref={imageInputRef} className="hidden-input" type="file" accept="image/*" onChange={handleImageFileChange} />
            <input ref={backgroundInputRef} className="hidden-input" type="file" accept="image/*" onChange={handleBackgroundFileChange} />
            <div className="inspector-section insert-section"><div className="section-title">插入</div><div className="insert-actions"><button onClick={addText}>T 文本</button><button onClick={addShape}>◇ 形状</button><button onClick={() => chooseImage()}>▧ 图片</button></div></div>
            {!selectedElement && <div className="empty-inspector"><div className="empty-icon">✦</div><strong>选择一个元素</strong><span>点击画布中的文本、形状或图片，属性面板会自动展开；选中后按 Delete 可删除。</span><button className="outline-button" onClick={() => chooseImage()}>插入本地图片</button></div>}
            {selectedElement && <div className="inspector-content">
              {selectedElement.type === 'text' && <div className="inspector-section"><div className="section-title">文本</div><label className="field"><span>内容</span><textarea value={selectedElement.text} onChange={(event) => updateElement(selectedElement.id, (item) => item.type === 'text' ? { ...item, text: event.target.value } : item)} /></label><div className="field-grid"><NumberField label="字号" value={selectedElement.style?.font_size ?? 24} onChange={(value) => updateElement(selectedElement.id, (item) => item.type === 'text' ? { ...item, style: { ...item.style, font_size: value } } : item)} /><label className="field compact-field"><span>颜色</span><input type="color" value={selectedElement.style?.color ?? '#111827'} onChange={(event) => updateElement(selectedElement.id, (item) => item.type === 'text' ? { ...item, style: { ...item.style, color: event.target.value } } : item)} /></label></div><div className="segmented"><button className={selectedElement.style?.bold ? 'active' : ''} onClick={() => updateElement(selectedElement.id, (item) => item.type === 'text' ? { ...item, style: { ...item.style, bold: !item.style?.bold } } : item)}>粗体</button><button className={selectedElement.style?.italic ? 'active' : ''} onClick={() => updateElement(selectedElement.id, (item) => item.type === 'text' ? { ...item, style: { ...item.style, italic: !item.style?.italic } } : item)}>斜体</button></div></div>}
              {selectedElement.type === 'shape' && <div className="inspector-section"><div className="section-title">形状</div><label className="field"><span>类型</span><select value={selectedElement.shape ?? 'rect'} onChange={(event) => updateElement(selectedElement.id, (item) => item.type === 'shape' ? { ...item, shape: event.target.value as ShapeElement['shape'] } : item)}><option value="rect">矩形</option><option value="roundRect">圆角矩形</option><option value="ellipse">椭圆</option><option value="line">线条</option></select></label><div className="field-grid"><label className="field compact-field"><span>填充</span><input type="color" value={selectedElement.fill?.color ?? '#E2E8F0'} onChange={(event) => updateElement(selectedElement.id, (item) => item.type === 'shape' ? { ...item, fill: { ...item.fill, color: event.target.value } } : item)} /></label><label className="field compact-field"><span>描边</span><input type="color" value={selectedElement.stroke?.color ?? '#94A3B8'} onChange={(event) => updateElement(selectedElement.id, (item) => item.type === 'shape' ? { ...item, stroke: { ...item.stroke, color: event.target.value } } : item)} /></label></div></div>}
              {selectedElement.type === 'image' && <div className="inspector-section"><div className="section-title">图片</div><button className="outline-button" onClick={() => chooseImage(selectedElement.id)}>替换图片</button><label className="field"><span>适应方式</span><select value={selectedElement.fit ?? 'contain'} onChange={(event) => updateElement(selectedElement.id, (item) => item.type === 'image' ? { ...item, fit: event.target.value as ImageElement['fit'] } : item)}><option value="contain">完整显示</option><option value="cover">铺满裁切</option><option value="stretch">拉伸填充</option></select></label></div>}
              {(selectedElement.type === 'image' || selectedElement.type === 'shape') && <div className="inspector-section"><div className="section-title">变换</div><div className="transform-actions"><button onClick={() => scaleSelected(0.9)}>缩小</button><button onClick={() => scaleSelected(1.1)}>放大</button><button onClick={() => rotateSelected(-15)}>↶ 左转 15°</button><button onClick={() => rotateSelected(15)}>↷ 右转 15°</button><button className={selectedElement.flipX ? 'active' : ''} onClick={() => flipSelected('x')}>水平翻转</button><button className={selectedElement.flipY ? 'active' : ''} onClick={() => flipSelected('y')}>垂直翻转</button></div><div className="transform-angle">当前角度：{selectedElement.rotation ?? 0}° · 水平：{selectedElement.flipX ? '已翻转' : '正常'} · 垂直：{selectedElement.flipY ? '已翻转' : '正常'}</div></div>}
              <div className="inspector-section"><div className="section-title">操作</div><button className="danger-button" onClick={() => deleteElement(selectedElement.id)}>删除元素</button><p className="muted-copy">选中后也可以直接按 Delete 或 Backspace 删除。</p></div>
            </div>}
            <div className="inspector-section slide-settings">
              <div className="section-title">页面背景</div>
              <div className="background-preview" style={backgroundStyle(slide.background)} />
              <label className="field compact-field"><span>背景颜色</span><input type="color" value={slide.background.color} onChange={(event) => updateSlide({ background: { ...slide.background, color: event.target.value } })} /></label>
              <div className="background-actions">
                <button className="outline-button" onClick={chooseBackgroundImage}>{slide.background.image ? '更换背景图' : '上传背景图'}</button>
                {slide.background.image && <button className="ghost-danger" onClick={removeBackgroundImage}>移除</button>}
              </div>
              {slide.background.image && <label className="field compact-field"><span>图片填充</span><select value={slide.background.fit ?? 'contain'} onChange={(event) => updateSlide({ background: { ...slide.background, fit: event.target.value as SlideIR['background']['fit'] } })}><option value="contain">完整显示（不裁切）</option><option value="cover">铺满裁切</option><option value="stretch">拉伸填充</option></select></label>}
              {slide.background.image && <p className="muted-copy">「铺满裁切」会裁掉图片边缘；想看到整张图请选「完整显示」。</p>}
            </div>
            </section>
          </aside>
        </div>
        )}
        <footer className="bottom-status"><span className="online-dot" /> 本地编辑模式 · 生成状态：{formatStep(job)}<span className="footer-spacer" /><span>Deckly Canvas v0.1</span></footer>
      </main>

      {presenting && (
        <div className="presentation-overlay" role="dialog" aria-modal="true" aria-label="幻灯片播放">
          <div className="presentation-topbar">
            <span>{deck.title} · {presentIndex + 1} / {deck.slides.length}</span>
            <button type="button" onClick={() => setPresenting(false)} aria-label="退出播放" title="退出播放（Esc）">×</button>
          </div>
          <div
            className="presentation-shell"
            onClick={() => setPresentIndex((index) => Math.min(index + 1, deck.slides.length - 1))}
            title="点击进入下一页"
          >
            <div className="presentation-frame" style={{ transform: `scale(${presentScale})` }}>
              <div className="presentation-stage" style={backgroundStyle(presentationSlide.background)}>
                {presentationSlide.elements.slice().sort((a, b) => (a.z_index ?? 0) - (b.z_index ?? 0)).map((element) => renderElement(element, presentationSlide, false, () => undefined))}
              </div>
            </div>
          </div>
          <div className="presentation-controls">
            <button type="button" onClick={() => setPresentIndex((index) => Math.max(index - 1, 0))} disabled={presentIndex === 0} aria-label="上一页">‹</button>
            <span>{presentIndex + 1} / {deck.slides.length}</span>
            <button type="button" onClick={() => setPresentIndex((index) => Math.min(index + 1, deck.slides.length - 1))} disabled={presentIndex === deck.slides.length - 1} aria-label="下一页">›</button>
          </div>
        </div>
      )}
    </div>
  );
}

export default App;

