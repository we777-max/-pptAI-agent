import { useEffect, useMemo, useState, type ChangeEvent, type FormEvent } from 'react';
import {
  createBrandAsset, createKnowledge, createMcpServer, createMemory, createSkill,
  deleteBrandAsset, deleteKnowledge, deleteMemory, discoverMcpTools,
  installCatalogSkill, listBrandAssets, listKnowledge, listMcpServers, listMcpTools,
  listMemories, listSkillCatalog, listSkills, listTemplates, recommendSkills, searchKnowledge,
  updateBrandAsset, updateMcpServer, updateMcpTool, updateSkill,
} from './api';
import type {
  AgentMemory, AgentSkill, BrandAsset, KnowledgeDocument, McpServer, McpTool,
  SearchHit, SkillCatalogItem, StyleTemplate,
} from './api';

export type ResourceSection = 'templates' | 'inspiration' | 'brand' | 'skills';
type ResourceTab = 'knowledge' | 'memory' | 'catalog' | 'installed' | 'mcp';

const ROLE_OPTIONS = [
  ['planner', '策划'],
  ['slide_writer', '文案'],
  ['visual_director', '视觉'],
  ['creative_designer', '创意设计'],
  ['reviewer', '审核'],
] as const;

const ROLE_LABELS = Object.fromEntries(ROLE_OPTIONS) as Record<string, string>;

export function ResourceHub({ section, onSelectTemplate }: { section: ResourceSection; onSelectTemplate?: (templateId: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [knowledge, setKnowledge] = useState<KnowledgeDocument[]>([]);
  const [memories, setMemories] = useState<AgentMemory[]>([]);
  const [assets, setAssets] = useState<BrandAsset[]>([]);
  const [skills, setSkills] = useState<AgentSkill[]>([]);
  const [catalog, setCatalog] = useState<SkillCatalogItem[]>([]);
  const [servers, setServers] = useState<McpServer[]>([]);
  const [tools, setTools] = useState<McpTool[]>([]);
  const [templates, setTemplates] = useState<StyleTemplate[]>([]);
  const [tab, setTab] = useState<ResourceTab>(section === 'skills' ? 'catalog' : 'knowledge');
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [kind, setKind] = useState('guideline');
  const [category, setCategory] = useState('场景');
  const [whenToUse, setWhenToUse] = useState('');
  const [keywords, setKeywords] = useState('');
  const [roles, setRoles] = useState<string[]>(['planner', 'slide_writer']);
  const [colorPrimary, setColorPrimary] = useState('#2563EB');
  const [colorSecondary, setColorSecondary] = useState('');
  const [fontValue, setFontValue] = useState('');
  const [logoSrc, setLogoSrc] = useState('');
  const [logoPosition, setLogoPosition] = useState<'top-right' | 'bottom-left' | 'center'>('top-right');
  const [recommendationQuery, setRecommendationQuery] = useState('');
  const [recommendedNames, setRecommendedNames] = useState<Set<string>>(new Set());

  async function refresh() {
    setError('');
    try {
      if (section === 'templates') {
        setTemplates(await listTemplates());
      } else if (section === 'inspiration') {
        const [docs, memoryRows] = await Promise.all([listKnowledge(), listMemories()]);
        setKnowledge(docs); setMemories(memoryRows);
      } else if (section === 'brand') {
        setAssets(await listBrandAssets());
      } else {
        const [skillRows, catalogRows, serverRows, toolRows] = await Promise.all([
          listSkills(), listSkillCatalog(), listMcpServers(), listMcpTools(),
        ]);
        setSkills(skillRows); setCatalog(catalogRows); setServers(serverRows); setTools(toolRows);
      }
    } catch (reason) { setError(reason instanceof Error ? reason.message : '加载失败'); }
  }

  useEffect(() => {
    setTab(section === 'skills' ? 'catalog' : 'knowledge');
    void refresh();
  }, [section]);

  function handleLogoFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file || !file.type.startsWith('image/')) {
      setError('请选择 PNG / JPG / WEBP 图片文件');
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        setLogoSrc(reader.result);
        if (!title.trim()) setTitle(file.name.replace(/\.[^.]+$/, ''));
        setError('');
      }
    };
    reader.onerror = () => setError('Logo 图片读取失败');
    reader.readAsDataURL(file);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    // 颜色/字体/Logo 用结构化输入，备注文本是可选的。
    const contentRequired = !(section === 'brand' && (kind === 'color' || kind === 'font' || kind === 'logo'));
    if (!title.trim() || (contentRequired && !content.trim())) return;
    if (section === 'brand' && kind === 'logo' && !logoSrc) {
      setError('请先上传一张 Logo 图片');
      return;
    }
    setBusy(true); setError('');
    try {
      if (section === 'inspiration' && tab === 'knowledge') await createKnowledge(title.trim(), content.trim());
      else if (section === 'inspiration') await createMemory(title.trim(), content.trim());
      else if (section === 'brand' && kind === 'color') {
        await createBrandAsset(title.trim(), 'color', content.trim(), {
          text: content.trim(), hex: colorPrimary, ...(colorSecondary ? { hex2: colorSecondary } : {}),
        });
      } else if (section === 'brand' && kind === 'font') {
        await createBrandAsset(title.trim(), 'font', content.trim(), { text: content.trim(), font: fontValue.trim() });
      } else if (section === 'brand' && kind === 'logo') {
        await createBrandAsset(title.trim(), 'logo', content.trim() || '品牌 Logo 水印', {
          text: content.trim() || '品牌 Logo 水印',
          src: logoSrc,
          position: logoPosition,
          opacity: logoPosition === 'center' ? 0.14 : 0.9,
          auto_invert: true,
        });
      } else if (section === 'brand') await createBrandAsset(title.trim(), kind, content.trim());
      else if (tab === 'installed') {
        await createSkill({
          name: title.trim(),
          description: content.trim().slice(0, 180),
          instructions: content.trim(),
          allowed_roles: roles,
          category,
          when_to_use: whenToUse.trim(),
          keywords: keywords.split(/[，,]/).map((item) => item.trim()).filter(Boolean),
        });
      } else await createMcpServer(title.trim(), content.trim());
      setTitle(''); setContent(''); setWhenToUse(''); setKeywords(''); setColorSecondary(''); setFontValue(''); setLogoSrc(''); await refresh();
    } catch (reason) { setError(reason instanceof Error ? reason.message : '保存失败'); }
    finally { setBusy(false); }
  }

  async function runSearch() {
    if (!query.trim()) return;
    setBusy(true);
    try { setHits(await searchKnowledge(query.trim())); }
    catch (reason) { setError(reason instanceof Error ? reason.message : '检索失败'); }
    finally { setBusy(false); }
  }

  async function runRecommendation() {
    if (!recommendationQuery.trim()) return;
    setBusy(true); setError('');
    try {
      const rows = await recommendSkills(recommendationQuery.trim());
      setRecommendedNames(new Set(rows.map((item) => item.name)));
    } catch (reason) { setError(reason instanceof Error ? reason.message : '推荐失败'); }
    finally { setBusy(false); }
  }

  async function installSkill(name: string) {
    setBusy(true); setError('');
    try { await installCatalogSkill(name); await refresh(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : '安装失败'); }
    finally { setBusy(false); }
  }

  // 外部 SKILL.md 导入：前端解析 frontmatter 后预填「创建自定义 Skill」表单。
  async function handleSkillFileImport(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    try {
      const raw = await file.text();
      const frontmatter = raw.match(/^---\r?\n([\s\S]*?)\r?\n---/);
      const fields: Record<string, string> = {};
      if (frontmatter) {
        for (const line of frontmatter[1].split(/\r?\n/)) {
          const match = line.match(/^([\w-]+):\s*(.+)$/);
          if (match) fields[match[1].toLowerCase()] = match[2].replace(/^[>|][+-]?\s*/, '').trim();
        }
      }
      const bodyAfterFrontmatter = raw.replace(/^---[\s\S]*?---/, '').trim();
      const name = fields.name || file.name.replace(/\.md$/i, '').toLowerCase();
      if (!/^[a-z0-9-]+$/.test(name)) {
        setError('SKILL.md 的 name 只能包含小写字母、数字和连字符，请导入后手动调整名称');
      }
      const description = fields.description || bodyAfterFrontmatter.split(/\r?\n\r?\n/)[0] || '';
      setTab('installed');
      setTitle(name);
      setContent(bodyAfterFrontmatter || description);
      setWhenToUse(fields['when-to-use'] ?? '');
      setKeywords(fields.keywords ?? '');
      setError('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'SKILL.md 读取失败');
    }
  }

  const sortedCatalog = useMemo(() => [...catalog].sort((a, b) => {
    const recommendedDelta = Number(recommendedNames.has(b.name)) - Number(recommendedNames.has(a.name));
    return recommendedDelta || a.category.localeCompare(b.category) || a.name.localeCompare(b.name);
  }), [catalog, recommendedNames]);

  const heading = section === 'templates' ? '风格模板库' : section === 'inspiration' ? '参考资料与长期记忆' : section === 'brand' ? '品牌规范' : '技能插件与 MCP';
  // 显式 boolean 注解阻止 TS 把 showForm 的假值分支窄化 section 类型。
  const showForm: boolean =
    (section !== 'skills' && section !== 'templates') ||
    (section === 'skills' && (tab === 'installed' || tab === 'mcp'));

  return (
    <section className="resource-hub">
      <div className="resource-hero"><div><span className="eyebrow">AGENT KNOWLEDGE</span><h1>{heading}</h1><p>{section === 'templates' ? '10 套内置视觉风格：配色、字体与构图体系。点击模板后在创作框预选，也可以在输入框输入 @ 引用。' : section === 'inspiration' ? '把行业报告、产品卖点、案例贴进来：创作时 Agent 会自动检索相关内容写进 PPT；明确告知的偏好会保存为长期记忆。' : section === 'brand' ? '设置品牌主色和字体后，无论选哪套模板都会强制使用你的品牌色；规范与语气文字会约束策划、视觉和审校 Agent。' : '从技能库安装现成能力，Agent 会按任务选择并只加载相关技能；项目 SKILL.md 也会被自动发现。'}</p></div><span className="resource-status">本地持久化</span></div>
      {section === 'inspiration' && <div className="resource-tabs"><button className={tab === 'knowledge' ? 'active' : ''} onClick={() => setTab('knowledge')}>文档资料</button><button className={tab === 'memory' ? 'active' : ''} onClick={() => setTab('memory')}>长期记忆</button></div>}
      {section === 'skills' && <div className="resource-tabs"><button className={tab === 'catalog' ? 'active' : ''} onClick={() => setTab('catalog')}>技能库</button><button className={tab === 'installed' ? 'active' : ''} onClick={() => setTab('installed')}>已安装</button><button className={tab === 'mcp' ? 'active' : ''} onClick={() => setTab('mcp')}>MCP 服务</button></div>}
      {error && <div className="resource-error">{error}</div>}

      {section === 'skills' && tab === 'catalog' && <div className="skill-recommender external-skill-hint">
        <div><strong>想用外部技能？</strong><span>点右边「导入 SKILL.md」从你自己的电脑选择文件即可创建（无需服务器权限）。也可以把文件放到服务器的 <code>/opt/deckly/.agents/skills/技能名/</code> 目录并重启后端，后端会自动发现注册。</span></div>
        <label className="skill-import-button">导入 SKILL.md<input type="file" accept=".md,text/markdown" onChange={(event) => void handleSkillFileImport(event)} /></label>
      </div>}
      {section === 'skills' && tab === 'catalog' && <div className="skill-recommender">
        <div><strong>让 Agent 推荐技能</strong><span>输入你准备制作的PPT，例如“融资路演，科技风，包含经营数据”。</span></div>
        <div className="skill-recommend-input"><input value={recommendationQuery} onChange={(event) => setRecommendationQuery(event.target.value)} placeholder="描述这次PPT任务" /><button disabled={busy} onClick={() => void runRecommendation()}>智能推荐</button></div>
      </div>}

      <div className={`resource-grid ${showForm ? '' : 'catalog-layout'}`}>
        {section === 'templates' && <div className="resource-list template-catalog">
          {templates.map((item) => (
            <article className="template-card" key={item.id}>
              <div className="template-preview" style={{ background: item.palette.background }}>
                <span className="template-preview-title" style={{ color: item.palette.ink }}>Aa</span>
                <span className="template-preview-accent" style={{ background: item.palette.accent }} />
                <span className="template-preview-surface" style={{ background: item.palette.surface }} />
              </div>
              <div className="template-body">
                <div className="skill-card-heading"><strong>{item.name}</strong><span className="skill-category">{item.display_font}</span></div>
                <p>{item.description}</p>
                <div className="template-colors">{[item.palette.background, item.palette.accent, item.palette.secondary, item.palette.surface].map((color, index) => <i key={index} style={{ background: color }} title={color} />)}</div>
              </div>
              <button type="button" onClick={() => onSelectTemplate?.(item.id)}>用这个风格</button>
            </article>
          ))}
          {templates.length === 0 && <div className="resource-empty">模板加载中或后端未启动。</div>}
        </div>}
        {showForm && <form className="resource-form" onSubmit={submit}>
          <h3>{section === 'inspiration' ? (tab === 'knowledge' ? '添加参考资料' : '写入记忆') : section === 'brand' ? '添加品牌规范' : tab === 'installed' ? '创建自定义 Skill' : '注册 MCP 服务'}</h3>
          <label>名称<input value={title} onChange={(event) => setTitle(event.target.value)} placeholder={tab === 'mcp' ? '例如：素材图库' : tab === 'installed' ? '例如：case-study-story' : section === 'brand' ? '例如：公司 VI' : '输入名称'} /></label>
          {section === 'brand' && <label>类型<select value={kind} onChange={(event) => setKind(event.target.value)}><option value="guideline">品牌规范</option><option value="color">颜色</option><option value="font">字体</option><option value="voice">语言风格</option><option value="logo">Logo</option></select></label>}
          {section === 'brand' && kind === 'color' && <>
            <label>主色（强制用于强调色与数据高亮）<span className="color-input-row"><input type="color" value={colorPrimary} onChange={(event) => setColorPrimary(event.target.value)} /><code>{colorPrimary.toUpperCase()}</code></span></label>
            <label>辅色（可选，用于第二强调）<span className="color-input-row"><input type="color" value={colorSecondary || '#94A3B8'} onChange={(event) => setColorSecondary(event.target.value)} /><code>{colorSecondary ? colorSecondary.toUpperCase() : '未设置'}</code></span></label>
          </>}
          {section === 'brand' && kind === 'font' && <label>字体名称<span className="color-input-row"><input value={fontValue} onChange={(event) => setFontValue(event.target.value)} placeholder="例如：Noto Serif CJK SC" list="brand-font-options" /><datalist id="brand-font-options"><option value="Microsoft YaHei" /><option value="Noto Serif CJK SC" /><option value="SimSun" /><option value="KaiTi" /><option value="Aptos" /><option value="Source Han Sans SC" /></datalist></span></label>}
          {section === 'brand' && kind === 'logo' && <>
            <label>上传 Logo / 校徽图片（推荐透明背景 PNG）<input type="file" accept="image/png,image/jpeg,image/webp,image/svg+xml" onChange={handleLogoFileChange} /></label>
            {logoSrc && <div style={{ padding: '10px', borderRadius: '8px', background: '#f4f4f8', border: '1px solid #e2e1ed', display: 'flex', justifyContent: 'center' }}><img src={logoSrc} alt="Logo 预览" style={{ maxHeight: '56px', maxWidth: '100%', objectFit: 'contain' }} /></div>}
            <label>PPT 显示位置<select value={logoPosition} onChange={(event) => setLogoPosition(event.target.value as 'top-right' | 'bottom-left' | 'center')}><option value="top-right">右上角校徽 / Logo</option><option value="bottom-left">左下角页脚</option><option value="center">居中半透明水印</option></select></label>
          </>}
          {section === 'skills' && tab === 'installed' && <>
            <label>分类<select value={category} onChange={(event) => setCategory(event.target.value)}><option>场景</option><option>策划</option><option>内容</option><option>视觉</option><option>品牌</option><option>质量</option><option>自定义</option></select></label>
            <label>什么时候使用<input value={whenToUse} onChange={(event) => setWhenToUse(event.target.value)} placeholder="例如：用户要求案例复盘时" /></label>
            <label>匹配关键词<input value={keywords} onChange={(event) => setKeywords(event.target.value)} placeholder="案例, 复盘, 经验" /></label>
            <fieldset className="role-picker"><legend>允许使用的 Agent</legend>{ROLE_OPTIONS.map(([value, label]) => <label key={value}><input type="checkbox" checked={roles.includes(value)} onChange={() => setRoles((current) => current.includes(value) ? current.filter((item) => item !== value) : [...current, value])} />{label}</label>)}</fieldset>
          </>}
          {!(section === 'brand' && (kind === 'color' || kind === 'font' || kind === 'logo')) && <label>{tab === 'mcp' ? 'HTTP JSON-RPC 地址' : section === 'skills' ? '技能说明与执行规范' : '内容'}<textarea value={content} onChange={(event) => setContent(event.target.value)} placeholder={tab === 'mcp' ? 'http://127.0.0.1:3001/mcp' : section === 'skills' ? '写明目标、关键判断标准、约束和执行方法' : section === 'brand' ? '例如：整体语气专业克制，面向管理层，避免网络用语' : '输入可供 Agent 使用的内容'} /></label>}
          {section === 'brand' && (kind === 'color' || kind === 'font' || kind === 'logo') && <label>备注（可选）<textarea value={content} onChange={(event) => setContent(event.target.value)} placeholder={kind === 'color' ? '例如：主色用于标题与关键数字，辅色用于图表第二系列' : kind === 'logo' ? '例如：每页右上角自动显示校徽，深色背景自动反白' : '例如：所有标题使用该衬线字体，正文用微软雅黑'} /></label>}
          <button className="primary-button" disabled={busy || (tab === 'installed' && roles.length === 0)}>{busy ? '处理中…' : '保存'}</button>
          {section === 'inspiration' && tab === 'knowledge' && <div className="resource-search"><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="测试检索，例如：品牌发布会" /><button type="button" disabled={busy} onClick={() => void runSearch()}>检索</button></div>}
        </form>}

        <div className={`resource-list ${tab === 'catalog' ? 'skill-catalog' : ''}`}>
          {hits.length > 0 && <div className="search-results"><h3>检索结果</h3>{hits.map((hit) => <article key={hit.id}><strong>{hit.title}</strong><span>相关度 {Math.round(hit.score * 100)}%</span><p>{hit.content.slice(0, 220)}</p></article>)}</div>}
          {section === 'inspiration' && tab === 'knowledge' && knowledge.map((item) => <article key={item.id}><div><strong>{item.title}</strong><span>{item.source_type} · {item.status}</span></div><button onClick={async () => { await deleteKnowledge(item.id); await refresh(); }}>删除</button></article>)}
          {section === 'inspiration' && tab === 'memory' && memories.map((item) => <article key={item.id}><div><strong>{item.key}</strong><span>{item.memory_type} · 权重 {item.importance}</span><p>{item.content}</p></div><button onClick={async () => { await deleteMemory(item.id); await refresh(); }}>删除</button></article>)}
          {section === 'brand' && assets.map((item) => <article key={item.id}><div><strong>{item.name}</strong><span>{item.asset_type}</span>{item.asset_type === 'color' && (item.value_json?.hex || item.value_json?.hex2) && <div className="template-colors">{[item.value_json.hex, item.value_json.hex2].filter(Boolean).map((color: string, index: number) => <i key={index} style={{ background: color }} title={color} />)}</div>}{item.asset_type === 'logo' && item.value_json?.src && <div style={{ margin: '6px 0', padding: '6px 10px', borderRadius: '6px', background: '#f4f4f8', display: 'inline-block' }}><img src={String(item.value_json.src)} alt={item.name} style={{ maxHeight: '36px', maxWidth: '180px', objectFit: 'contain', display: 'block' }} /></div>}<p>{String(item.value_json?.text ?? JSON.stringify(item.value_json))}</p></div><div className="resource-actions"><button onClick={async () => { await updateBrandAsset(item.id, { enabled: !item.enabled }); await refresh(); }}>{item.enabled ? '停用' : '启用'}</button><button onClick={async () => { await deleteBrandAsset(item.id); await refresh(); }}>删除</button></div></article>)}

          {section === 'skills' && tab === 'catalog' && sortedCatalog.map((item) => <article className={`skill-card ${recommendedNames.has(item.name) ? 'recommended' : ''}`} key={item.name}><div><div className="skill-card-heading"><strong>{item.name}</strong><span className="skill-category">{item.category}</span>{recommendedNames.has(item.name) && <span className="recommend-badge">本次推荐</span>}</div><p>{item.description}</p><small>适用：{item.when_to_use}</small><div className="skill-role-tags">{item.allowed_roles.map((role) => <span key={role}>{ROLE_LABELS[role] ?? role}</span>)}</div></div><button disabled={busy || (item.installed && item.enabled)} onClick={() => void installSkill(item.name)}>{item.installed ? item.enabled ? '已启用' : '重新启用' : '安装'}</button></article>)}

          {section === 'skills' && tab === 'installed' && skills.map((item) => { const metadata = item.input_schema_json?.['x-skill'] ?? {}; return <article key={item.id}><div><strong>{item.name}</strong><span>{item.source} · {metadata.category ?? '自定义'} · {item.allowed_roles_json.map((role) => ROLE_LABELS[role] ?? role).join(' / ')}</span><p>{item.description}</p>{metadata.when_to_use && <small>适用：{metadata.when_to_use}</small>}</div><button onClick={async () => { await updateSkill(item.id, { enabled: !item.enabled }); await refresh(); }}>{item.enabled ? '停用' : '启用'}</button></article>; })}

          {section === 'skills' && tab === 'mcp' && servers.map((server) => <article key={server.id}><div><strong>{server.name}</strong><span>{server.status} · {server.endpoint}</span>{server.last_error && <p>{server.last_error}</p>}</div><div className="resource-actions"><button onClick={async () => { await updateMcpServer(server.id, { enabled: !server.enabled }); await refresh(); }}>{server.enabled ? '停用' : '启用'}</button><button onClick={async () => { setBusy(true); try { await discoverMcpTools(server.id); await refresh(); } finally { setBusy(false); } }}>发现工具</button></div></article>)}
          {section === 'skills' && tab === 'mcp' && tools.map((tool) => <article key={tool.id} className="mcp-tool"><div><strong>{tool.name}</strong><span>{tool.description || '无描述'}</span></div><button onClick={async () => { await updateMcpTool(tool.id, { enabled: !tool.enabled, allowed_roles: tool.allowed_roles_json.length ? tool.allowed_roles_json : ['planner'] }); await refresh(); }}>{tool.enabled ? '禁用工具' : '允许 Planner'}</button></article>)}

          {((section === 'inspiration' && (tab === 'knowledge' ? knowledge.length === 0 : memories.length === 0)) || (section === 'brand' && assets.length === 0) || (section === 'skills' && ((tab === 'catalog' && catalog.length === 0) || (tab === 'installed' && skills.length === 0) || (tab === 'mcp' && servers.length === 0)))) && <div className="resource-empty">还没有内容，从左侧添加第一条。</div>}
        </div>
      </div>
    </section>
  );
}
