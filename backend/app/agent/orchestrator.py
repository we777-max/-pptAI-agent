from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass, replace
from time import sleep
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..clock import as_utc, utcnow
from ..config import Settings
from ..content_ir import (
    ContentBlock,
    CreativeSlideSource,
    DeckBrief,
    ImageAssetAnalysis,
    ReviewReport,
    SemanticDeckOutline,
    SlideContent,
    VisualSpec,
)
from ..integrations.pptagent import PptAgentAsset, PptAgentClient
from ..models import (
    AgentRun,
    AgentSession,
    AgentTask,
    Attachment,
    BrandAsset,
    McpServer,
    McpTool,
)
from ..services.knowledge import search_knowledge
from ..services.mcp import call_tool as call_remote_mcp_tool
from ..services.memory import maybe_remember_user_preference, search_memories
from ..services.skills import (
    enabled_skill_context,
    seed_builtin_skills,
    select_skills_for_request,
)
from ..slide_ir import DeckIR
from .agents import (
    CreativeDesignerAgent,
    ImageAttachmentInput,
    PlannerAgent,
    ReviewerAgent,
    SlideWriterAgent,
    SupervisorAgent,
    VisionIntakeAgent,
    VisualDirectorAgent,
)
from .layout import DeckOutline, OutlineSlide
from .provider import AgentProvider, AgentRequest, PlanResult
from .tools import ToolContext, ToolExecutor, build_tool_registry
from .workflow import (
    WorkflowFatalError,
    WorkflowLimitExceeded,
    WorkflowRuntime,
)

EventCallback = Callable[[str, dict[str, Any]], None]


@dataclass(frozen=True)
class MultiAgentArtifacts:
    brief: DeckBrief | None
    outline: SemanticDeckOutline
    contents: list[SlideContent]
    visual_specs: list[VisualSpec]
    creative_sources: list[CreativeSlideSource]
    review: ReviewReport
    image_analyses: list[ImageAssetAnalysis]
    generated_by: str

    def legacy_outline(self) -> DeckOutline:
        by_id = {item.slide_id: item for item in self.contents}
        visual = {item.slide_id: item for item in self.visual_specs}
        slides: list[OutlineSlide] = []
        for plan in self.outline.slides:
            content = by_id[plan.id]
            spec = visual[plan.id]
            bullets = [text for block in content.blocks for text in block.items]
            paragraph = next((block.text for block in content.blocks if block.text), "")
            layout = (
                "cover"
                if spec.template == "cover"
                else "section"
                if spec.template == "section"
                else "content"
            )
            slides.append(
                OutlineSlide(
                    layout=layout,
                    title=content.title,
                    subtitle=content.subtitle or paragraph,
                    bullets=bullets[:8],
                    notes=content.speaker_notes or None,
                )
            )
        return DeckOutline(title=self.outline.title, slides=slides)


class MultiAgentOrchestrator:
    """Coordinates role agents while keeping all mutations in the service transaction."""

    def __init__(
        self,
        session: Session,
        run: AgentRun,
        settings: Settings,
        request: AgentRequest,
        current: DeckIR,
        provider: AgentProvider,
        *,
        emit: EventCallback,
        image_attachments: tuple[ImageAttachmentInput, ...] = (),
    ) -> None:
        self.session = session
        self.run = run
        self.settings = settings
        self.request = request
        self.current = current
        self.provider = provider
        self.emit = emit
        self.image_attachments = image_attachments
        self.image_analyses: list[ImageAssetAnalysis] = []
        agent_session = session.get(AgentSession, run.session_id)
        project_id = agent_session.project_id if agent_session else None
        if agent_session and project_id:
            maybe_remember_user_preference(
                session,
                text=request.prompt,
                project_id=project_id,
                session_id=agent_session.id,
            )
        knowledge = search_knowledge(
            session, request.prompt, project_id=project_id, limit=settings.rag_top_k
        )
        memories = search_memories(
            session,
            request.prompt,
            project_id=project_id,
            session_id=run.session_id,
            limit=settings.memory_top_k,
        )
        brand_rows = session.scalars(
            select(BrandAsset).where(
                BrandAsset.enabled.is_(True),
                (BrandAsset.project_id == project_id)
                | (BrandAsset.project_id.is_(None)),
            )
        ).all()
        brand_assets = [
            {
                "id": item.id,
                "name": item.name,
                "type": item.asset_type,
                "value": item.value_json,
            }
            for item in brand_rows
        ]
        seed_builtin_skills(session)
        skills = enabled_skill_context(
            session,
            roles={
                "supervisor",
                "planner",
                "slide_writer",
                "visual_director",
                "creative_designer",
                "reviewer",
            },
        )
        requested_skills = tuple(
            str(name)
            for name in (run.result_json or {}).get("requested_skills", [])
            if isinstance(name, str)
        )
        style_template = str(
            (run.result_json or {}).get("style_template") or ""
        ).strip() or None
        region_raw = (run.result_json or {}).get("region_hint")
        region_hint = (
            tuple(float(value) for value in region_raw)
            if isinstance(region_raw, (list, tuple)) and len(region_raw) == 4
            else None
        )
        selected_skills = select_skills_for_request(
            skills, request.prompt, preferred_names=requested_skills
        )
        selected_skill_names = tuple(item["name"] for item in selected_skills)
        mcp_rows = session.execute(
            select(McpTool, McpServer)
            .join(McpServer, McpServer.id == McpTool.server_id)
            .where(McpServer.enabled.is_(True), McpTool.enabled.is_(True))
        ).all()
        mcp_tools = [
            {
                "id": tool.id,
                "server": server.name,
                "name": tool.name,
                "description": tool.description,
                "allowed_roles": tool.allowed_roles_json or [],
            }
            for tool, server in mcp_rows
        ]

        def mcp_caller(
            tool_id: str, arguments: dict[str, Any], role: str
        ) -> dict[str, Any]:
            tool = session.get(McpTool, tool_id)
            if not tool:
                raise ValueError("MCP tool not found")
            self.emit(
                "mcp.tool_started",
                {"tool_id": tool.id, "name": tool.name, "role": role},
            )
            try:
                result = call_remote_mcp_tool(session, tool, arguments, role, settings)
            except Exception as exc:
                self.emit(
                    "mcp.tool_failed",
                    {
                        "tool_id": tool.id,
                        "name": tool.name,
                        "role": role,
                        "error": str(exc)[:500],
                    },
                )
                raise
            self.emit(
                "mcp.tool_completed",
                {"tool_id": tool.id, "name": tool.name, "role": role},
            )
            return result

        self.request = replace(
            request,
            rag_context=tuple(
                f"[知识库:{item['title']}#{item['metadata'].get('chunk_index', 0)}] {item['content']}"
                for item in knowledge
            ),
            memory_context=request.memory_context + tuple(
                f"[记忆:{item['title']}] {item['content']}" for item in memories
            ),
            brand_context=tuple(
                f"[品牌:{item['name']}/{item['type']}] {json.dumps(item['value'], ensure_ascii=False)}"
                for item in brand_assets
            ),
            skill_context=tuple(
                _skill_prompt_context(item) for item in selected_skills
            ),
            skill_names=selected_skill_names,
            style_template=style_template,
            region_hint=region_hint,
        )
        if knowledge:
            self.emit(
                "rag.retrieved",
                {
                    "count": len(knowledge),
                    "citations": [
                        {
                            "title": item["title"],
                            "source": item["source"],
                            "score": item["score"],
                        }
                        for item in knowledge
                    ],
                },
            )
        if memories:
            self.emit(
                "memory.retrieved",
                {"count": len(memories), "keys": [item["title"] for item in memories]},
            )
        if skills:
            self.emit(
                "skill.available",
                {
                    "count": len(skills),
                    "names": [item["name"] for item in skills],
                    "selected": [item["name"] for item in selected_skills],
                },
            )
        self.registry = build_tool_registry()
        self.context = ToolContext(
            run_id=run.id,
            request=self.request.prompt,
            deck_summary=_deck_summary(current),
            history=self.request.history,
            attachments=self.request.attachment_texts,
            image_attachments=tuple(
                {
                    "id": item.id,
                    "filename": item.filename,
                    "content_type": item.content_type,
                }
                for item in image_attachments
            ),
            target_slide_id=self.request.target_slide_id,
            style_template=style_template,
            retrieved_knowledge=tuple(knowledge),
            retrieved_memories=tuple(memories),
            brand_assets=tuple(brand_assets),
            skills=tuple(selected_skills),
            mcp_tools=tuple(mcp_tools),
            mcp_caller=mcp_caller,
            emit=self.emit,
            is_cancelled=self._is_cancelled,
        )
        self.context.artifacts["resolved_mode"] = run.mode
        self.context.artifacts["selected_skills"] = list(selected_skill_names)
        self.tools = ToolExecutor(self.registry, self.context)
        self.workflow = WorkflowRuntime(
            run_id=run.id,
            emit=self.emit,
            checkpoint=self._checkpoint_workflow,
            is_cancelled=self._is_cancelled,
        )

    def propose_plan(self) -> tuple[PlanResult, DeckBrief, SemanticDeckOutline]:
        self._run_vision_intake()
        self._task(
            "supervisor",
            {"request": self.request.prompt, "requires_confirmation": True},
            lambda: SupervisorAgent().run(
                self.tools, self.settings, requires_confirmation=True
            ),
        )
        brief, outline, result = self._task(
            "planner",
            {"request": self.request.prompt},
            lambda: PlannerAgent().run(
                self.tools, self.provider, self.request, self.current
            ),
            serialize=lambda value: {
                "brief": value[0].model_dump(mode="json"),
                "outline": value[1].model_dump(mode="json"),
                "generated_by": value[2].generated_by,
            },
        )
        self.run.intent = "create_deck"
        self.run.edit_scope_json = {"kind": "deck", "slide_ids": []}
        self.run.brief_json = brief.model_dump(mode="json")
        self.run.outline_json = outline.model_dump(mode="json")
        self.run.provider = result.generated_by
        self.run.token_budget = self.settings.agent_run_token_budget
        self.session.commit()
        self.emit(
            "supervisor.routed",
            {"intent": self.run.intent, "scope": self.run.edit_scope_json},
        )
        self.emit("brief.ready", {"brief": self.run.brief_json})
        return result, brief, outline

    def analyze_images(self) -> list[ImageAssetAnalysis]:
        """Public, read-only entry point used by conversational image discussions."""

        return self._run_vision_intake()

    def execute_confirmed(
        self, *, legacy_outline: DeckOutline | None = None
    ) -> MultiAgentArtifacts:
        try:
            self._run_vision_intake()
            run_plan = self.context.artifacts.get("run_plan")
            if run_plan is None:
                run_plan = self._task(
                    "supervisor",
                    {"request": self.request.prompt, "requires_confirmation": False},
                    lambda: SupervisorAgent().run(
                        self.tools, self.settings, requires_confirmation=False
                    ),
                )
                self.run.intent = run_plan.intent
                self.run.edit_scope_json = run_plan.scope.model_dump(mode="json")

            self.workflow.start(intent=run_plan.intent, stages=list(run_plan.stages))
            requested_stages = set(run_plan.stages)
            brief = (
                DeckBrief.model_validate(self.run.brief_json)
                if self.run.brief_json
                else None
            )
            outline = (
                SemanticDeckOutline.model_validate(self.run.outline_json)
                if self.run.outline_json
                else None
            )

            if outline is None and legacy_outline is not None:
                from .agents.planner import semantic_outline

                outline = semantic_outline(legacy_outline, self.current)
            elif outline is None and {"brief", "outline"}.intersection(
                requested_stages
            ):
                planned = self.workflow.phase(
                    "plan",
                    lambda: self._task(
                        "planner",
                        {"request": self.request.prompt},
                        lambda: PlannerAgent().run(
                            self.tools, self.provider, self.request, self.current
                        ),
                        serialize=lambda value: {
                            "brief": value[0].model_dump(mode="json"),
                            "outline": value[1].model_dump(mode="json"),
                            "generated_by": value[2].generated_by,
                        },
                    ),
                )
                assert planned is not None
                brief, outline, result = planned
                self.run.provider = result.generated_by
            elif outline is None:
                outline = _outline_from_current(
                    self.current, target_slide_id=self.request.target_slide_id
                )
                brief = _brief_from_current(outline, self.request.prompt)

            assert outline is not None
            self.run.brief_json = brief.model_dump(mode="json") if brief else None
            self.run.outline_json = outline.model_dump(mode="json")
            self.context.artifacts["outline"] = outline
            if brief:
                self.context.artifacts["brief"] = brief
            self.session.commit()

            if "write" in requested_stages:
                contents = self.workflow.phase(
                    "write",
                    lambda: self._run_writers(outline),
                    metadata={"parallel": True, "slides": len(outline.slides)},
                )
                assert contents is not None
            else:
                contents = _contents_from_current(outline, self.current)
                self.context.artifacts["contents"] = {
                    item.slide_id: item for item in contents
                }
                missing_ids = _slides_missing_content(outline, contents)
                if missing_ids:
                    # A restyle request often arrives after a weak/partial run. Reusing
                    # title-only pages would preserve the defect, so repair only those
                    # pages before visual design instead of silently decorating them.
                    self.emit(
                        "workflow.content_repair_requested",
                        {
                            "slide_ids": sorted(missing_ids),
                            "reason": "title_only_pages",
                        },
                    )
                    requested_stages.add("write")
                    contents = self.workflow.phase(
                        "write_repair",
                        lambda: self._run_writers(
                            outline,
                            selected_ids=missing_ids,
                            existing=contents,
                        ),
                        metadata={"parallel": True, "slides": len(missing_ids)},
                    )
                    assert contents is not None

            visual_specs = self.workflow.phase(
                "visual",
                lambda: self._task(
                    "visual_director",
                    {"slide_ids": [item.id for item in outline.slides]},
                    lambda: VisualDirectorAgent().run(
                        self.tools, outline, contents, self.image_analyses
                    ),
                ),
            )
            assert visual_specs is not None
            # 把品牌硬覆盖结果显式推给前端，让用户看到品牌资产确实生效了。
            brand_applied = next(
                (spec.brand_overrides for spec in visual_specs if spec.brand_overrides),
                None,
            )
            if brand_applied:
                self.emit(
                    "brand.applied",
                    {"overrides": brand_applied, "slides": len(visual_specs)},
                )

            creative_sources = self._creative_phase(
                outline, contents, visual_specs, requested_stages
            )
            review = self._review_phase(outline, round_number=0)

            max_rounds = max(0, self.settings.agent_review_max_rounds)
            while review.verdict == "revise" and self.run.review_round < max_rounds:
                self.run.review_round += 1
                self.session.commit()
                dimensions = {issue.dimension for issue in review.issues}
                revise_ids = set(review.revise_slide_ids)
                self.emit(
                    "review.revision_requested",
                    {
                        "round": self.run.review_round,
                        "slide_ids": sorted(revise_ids),
                        "dimensions": sorted(dimensions),
                    },
                )
                if (
                    dimensions.intersection({"content", "source"})
                    and "write" in requested_stages
                ):
                    selected_ids = frozenset(revise_ids)
                    existing_contents = contents

                    def revise_content(
                        selected_ids: frozenset[str] = selected_ids,
                        existing_contents: list[SlideContent] = existing_contents,
                    ) -> list[SlideContent]:
                        return self._run_writers(
                            outline,
                            selected_ids=set(selected_ids) or None,
                            existing=existing_contents,
                        )

                    revised = self.workflow.phase(
                        f"revision_{self.run.review_round}_write",
                        revise_content,
                    )
                    assert revised is not None
                    contents = revised
                if dimensions.intersection({"content", "source", "visual", "brand"}):
                    round_number = self.run.review_round
                    target_ids = sorted(revise_ids)
                    current_contents = contents

                    def revise_visuals(
                        round_number: int = round_number,
                        target_ids: list[str] = target_ids,
                        current_contents: list[SlideContent] = current_contents,
                    ) -> list[VisualSpec]:
                        return self._task(
                            "visual_director",
                            {"round": round_number, "slide_ids": target_ids},
                            lambda: VisualDirectorAgent().run(
                                self.tools,
                                outline,
                                current_contents,
                                self.image_analyses,
                            ),
                        )

                    revised_visuals = self.workflow.phase(
                        f"revision_{self.run.review_round}_visual",
                        revise_visuals,
                    )
                    assert revised_visuals is not None
                    visual_specs = revised_visuals
                    creative_sources = self._creative_phase(
                        outline,
                        contents,
                        visual_specs,
                        requested_stages,
                        phase_name=f"revision_{self.run.review_round}_creative",
                    )
                review = self._review_phase(outline, round_number=self.run.review_round)

            if review.verdict == "block":
                raise RuntimeError("质量审查未通过，工作流已阻止低质量结果写入画布")

            generated_by = self.run.provider or getattr(self.provider, "name", "mock")
            artifacts = MultiAgentArtifacts(
                brief,
                outline,
                contents,
                visual_specs,
                creative_sources,
                review,
                self.image_analyses,
                generated_by,
            )
            checkpoint = dict(self.run.result_json or {})
            self.run.result_json = {
                **checkpoint,
                "content": [item.model_dump(mode="json") for item in contents],
                "visual": [item.model_dump(mode="json") for item in visual_specs],
                "creative": [
                    {
                        "slide_id": item.slide_id,
                        "asset_ids": item.asset_ids,
                        "html_chars": len(item.html),
                    }
                    for item in creative_sources
                ],
                "review": review.model_dump(mode="json"),
                "image_analyses": [
                    item.model_dump(mode="json") for item in self.image_analyses
                ],
                "tool_audit": self.context.audit_log,
            }
            self.session.commit()
            self.workflow.finish(verdict=review.verdict)
            return artifacts
        except Exception as exc:
            self.workflow.fail(exc)
            raise

    def _creative_phase(
        self,
        outline: SemanticDeckOutline,
        contents: list[SlideContent],
        visual_specs: list[VisualSpec],
        requested_stages: set[str],
        *,
        phase_name: str = "creative",
    ) -> list[CreativeSlideSource]:
        if "creative" not in requested_stages:
            self.context.artifacts["creative_expected"] = False
            self.context.artifacts["creative_sources"] = {}
            return []
        if self.settings.pptagent_mode == "off":
            if "ppt-master" in self.request.skill_names:
                raise RuntimeError(
                    "已选择 ppt-master，但 PPTAgent 创意服务当前被关闭；请启用后重试"
                )
            self.context.artifacts["creative_expected"] = False
            self.context.artifacts["creative_sources"] = {}
            return []

        def create() -> list[CreativeSlideSource]:
            PptAgentClient(self.settings).health()
            sources = self._run_creative_designers(
                outline,
                contents,
                visual_specs,
                asset_refs=self._creative_asset_refs(),
            )
            self.emit(
                "creative.sources_ready",
                {"engine": "pptagent", "count": len(sources)},
            )
            return sources

        strict_creative = self.settings.pptagent_mode == "required"
        self.emit(
            "creative.mode_selected",
            {
                "mode": self.settings.pptagent_mode,
                "skills": list(self.request.skill_names),
            },
        )
        sources = self.workflow.phase(
            phase_name,
            create,
            optional=self.settings.pptagent_mode == "auto" and not strict_creative,
        )
        if sources is None:
            self.emit(
                "creative.fallback",
                {
                    "stage": "authoring",
                    "error": "PPTAgent 创意阶段不可用，已回退到内置布局",
                },
            )
            sources = []
        self.context.artifacts["creative_expected"] = bool(sources)
        self.context.artifacts["creative_sources"] = {
            item.slide_id: item for item in sources
        }
        return sources

    def _run_creative_designers(
        self,
        outline: SemanticDeckOutline,
        contents: list[SlideContent],
        visual_specs: list[VisualSpec],
        *,
        asset_refs: tuple[dict[str, str], ...],
    ) -> list[CreativeSlideSource]:
        content_by_id = {item.slide_id: item for item in contents}
        visual_by_id = {item.slide_id: item for item in visual_specs}
        queued: list[tuple[int, AgentTask, int]] = []
        for index, slide in enumerate(outline.slides):
            task = self._start_task(
                "creative_designer",
                {"slide_id": slide.id, "index": index, "engine": "pptagent"},
                attempt=1,
            )
            queued.append((index, task, 1))

        designer = CreativeDesignerAgent()

        def design(index: int) -> CreativeSlideSource:
            slide = outline.slides[index]
            return designer.design_one(
                self.request,
                self.current,
                content_by_id[slide.id],
                visual_by_id[slide.id],
                provider=self.provider,
                index=index,
                total=len(outline.slides),
                asset_refs=asset_refs,
            )

        max_workers = min(
            max(1, self.settings.agent_max_parallel_designers),
            max(1, len(outline.slides)),
        )
        results: dict[str, CreativeSlideSource] = {}
        with ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="creative-designer"
        ) as pool:
            futures = [
                (index, task, attempt, pool.submit(design, index))
                for index, task, attempt in queued
            ]
            for index, task, attempt, future in futures:
                try:
                    source = future.result(
                        timeout=self.settings.agent_task_timeout_seconds
                    )
                    results[source.slide_id] = source
                    self._finish_task(task, source)
                except TimeoutError as exc:
                    failure = RuntimeError("Creative Designer task timed out")
                    self._fail_task(task, failure)
                    if attempt < self.settings.agent_task_max_attempts:
                        self._emit_retry(task, attempt + 1, "timeout")
                        retry = self._start_task(
                            "creative_designer", task.input_json, attempt=attempt + 1
                        )
                        futures.append(
                            (index, retry, attempt + 1, pool.submit(design, index))
                        )
                        continue
                    raise failure from exc
                except Exception as exc:
                    self._fail_task(task, exc)
                    if isinstance(exc, WorkflowFatalError):
                        raise
                    if attempt < self.settings.agent_task_max_attempts:
                        self._emit_retry(task, attempt + 1, str(exc))
                        retry = self._start_task(
                            "creative_designer", task.input_json, attempt=attempt + 1
                        )
                        futures.append(
                            (index, retry, attempt + 1, pool.submit(design, index))
                        )
                        continue
                    raise
        return [results[slide.id] for slide in outline.slides]

    def _review_phase(
        self, outline: SemanticDeckOutline, *, round_number: int
    ) -> ReviewReport:
        review = self.workflow.phase(
            "review" if round_number == 0 else f"revision_{round_number}_review",
            lambda: self._task(
                "reviewer",
                {
                    "round": round_number,
                    "slide_ids": [item.id for item in outline.slides],
                },
                lambda: ReviewerAgent().run(self.tools),
            ),
        )
        assert review is not None
        self.emit("review.completed", review.model_dump(mode="json"))
        return review

    def _creative_asset_refs(self) -> tuple[dict[str, str], ...]:
        """Expose stable, container-local asset names without leaking host paths."""

        summaries = {item.attachment_id: item.summary for item in self.image_analyses}
        refs: list[dict[str, str]] = []
        for item in self.image_attachments:
            try:
                asset = PptAgentAsset.from_file(
                    asset_id=item.id,
                    filename=item.filename,
                    content_type=item.content_type,
                    path=item.storage_path,
                )
            except OSError:
                continue
            refs.append(asset.reference(summaries.get(item.id, "用户上传素材")))
        return tuple(refs)

    def _run_vision_intake(self) -> list[ImageAssetAnalysis]:
        """Analyze each uploaded image once and pass only its summary downstream."""

        if self.image_analyses:
            return self.image_analyses
        limit = max(0, self.settings.agent_vision_max_images)
        selected = self.image_attachments[:limit] if limit else ()
        skipped = len(self.image_attachments) - len(selected)
        if skipped:
            self.emit(
                "image.analysis_limited",
                {"accepted": len(selected), "skipped": skipped, "limit": limit},
            )
        if not selected:
            return []
        analyses = self._task(
            "vision_intake",
            {
                "attachment_ids": [item.id for item in selected],
                "enabled": self.settings.agent_vision_enabled,
            },
            lambda: VisionIntakeAgent().run(
                self.tools,
                self.provider,
                selected,
                enabled=self.settings.agent_vision_enabled,
            ),
            serialize=lambda value: {
                "images": [item.model_dump(mode="json") for item in value]
            },
        )
        self.image_analyses = analyses
        self.context.artifacts["image_analyses"] = {
            item.attachment_id: item for item in analyses
        }
        for analysis in analyses:
            attachment = self.session.get(Attachment, analysis.attachment_id)
            if attachment:
                attachment.image_analysis_json = analysis.model_dump(mode="json")
        self.request = replace(
            self.request,
            image_context=tuple(item.prompt_summary() for item in analyses),
        )
        self.emit(
            "image.analysis_ready",
            {
                "images": [
                    {
                        "attachment_id": item.attachment_id,
                        "asset_type": item.asset_type,
                        "intent": item.intent,
                        "summary": item.summary,
                        "needs_confirmation": item.needs_confirmation,
                        "error": item.analysis_error,
                    }
                    for item in analyses
                ]
            },
        )
        self.session.commit()
        return analyses

    def _run_writers(
        self,
        outline: SemanticDeckOutline,
        *,
        selected_ids: set[str] | None = None,
        existing: list[SlideContent] | None = None,
    ) -> list[SlideContent]:
        selected = [
            (index, slide)
            for index, slide in enumerate(outline.slides)
            if selected_ids is None or slide.id in selected_ids
        ]
        existing_by_id = {item.slide_id: item for item in existing or []}
        tasks: list[tuple[int, Any, int]] = []
        for index, slide in selected:
            task = self._start_task(
                "slide_writer", {"slide_id": slide.id, "index": index}, attempt=1
            )
            tasks.append((index, task, 1))

        def write(
            index: int,
        ) -> tuple[
            SlideContent, list[dict[str, Any]], list[tuple[str, dict[str, Any]]]
        ]:
            tool_events: list[tuple[str, dict[str, Any]]] = []
            local_context = ToolContext(
                run_id=self.run.id,
                request=self.context.request,
                deck_summary=self.context.deck_summary,
                history=self.context.history,
                attachments=self.context.attachments,
                image_attachments=self.context.image_attachments,
                target_slide_id=self.context.target_slide_id,
                retrieved_knowledge=self.context.retrieved_knowledge,
                retrieved_memories=self.context.retrieved_memories,
                brand_assets=self.context.brand_assets,
                skills=self.context.skills,
                mcp_tools=self.context.mcp_tools,
                mcp_caller=self.context.mcp_caller,
                artifacts={"outline": outline},
                emit=lambda event_type, payload: tool_events.append(
                    (event_type, payload)
                ),
                is_cancelled=lambda: bool(self.run.cancel_requested),
            )
            local_tools = ToolExecutor(self.registry, local_context)
            content = SlideWriterAgent().write(
                local_tools,
                self.provider,
                self.request,
                self.current,
                index=index,
                total=len(outline.slides),
            )
            return content, local_context.audit_log, tool_events

        max_workers = min(
            max(1, self.settings.agent_max_parallel_writers), max(1, len(selected))
        )
        results: dict[str, SlideContent] = dict(existing_by_id)
        with ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="slide-writer"
        ) as pool:
            futures = [
                (index, task, attempt, pool.submit(write, index))
                for index, task, attempt in tasks
            ]
            for index, task, attempt, future in futures:
                try:
                    content, audit, tool_events = future.result(
                        timeout=self.settings.agent_task_timeout_seconds
                    )
                    self.context.artifacts.setdefault("contents", {})[
                        content.slide_id
                    ] = content
                    self.context.audit_log.extend(audit)
                    for event_type, payload in tool_events:
                        self.emit(event_type, payload)
                    results[content.slide_id] = content
                    self._finish_task(task, content)
                    self.emit(
                        "slide.content_ready",
                        {"slide_id": content.slide_id, "index": index},
                    )
                except TimeoutError as exc:
                    self._fail_task(task, RuntimeError("Slide Writer task timed out"))
                    if attempt < self.settings.agent_task_max_attempts:
                        self._emit_retry(task, attempt + 1, "timeout")
                        retry = self._start_task(
                            "slide_writer",
                            task.input_json,
                            attempt=attempt + 1,
                        )
                        futures.append(
                            (index, retry, attempt + 1, pool.submit(write, index))
                        )
                        continue
                    raise RuntimeError("Slide Writer task timed out") from exc
                except Exception as exc:
                    self._fail_task(task, exc)
                    if isinstance(exc, WorkflowFatalError):
                        raise
                    if attempt < self.settings.agent_task_max_attempts:
                        self._emit_retry(task, attempt + 1, str(exc))
                        retry = self._start_task(
                            "slide_writer",
                            task.input_json,
                            attempt=attempt + 1,
                        )
                        futures.append(
                            (index, retry, attempt + 1, pool.submit(write, index))
                        )
                        continue
                    raise
        return [results[slide.id] for slide in outline.slides]

    def _task(
        self, agent_type: str, input_json: dict[str, Any], call, *, serialize=None
    ):
        last_error: Exception | None = None
        for attempt in range(1, max(1, self.settings.agent_task_max_attempts) + 1):
            task = self._start_task(agent_type, input_json, attempt=attempt)
            try:
                result = call()
                self._finish_task(task, result, serialize=serialize)
                return result
            except Exception as exc:
                last_error = exc
                self._fail_task(task, exc)
                if isinstance(exc, WorkflowFatalError):
                    raise
                if attempt < max(1, self.settings.agent_task_max_attempts):
                    self._emit_retry(task, attempt + 1, str(exc))
                    sleep(min(0.25 * attempt, 0.75))
        assert last_error is not None
        raise last_error

    def _start_task(
        self, agent_type: str, input_json: dict[str, Any], *, attempt: int
    ) -> AgentTask:
        self.workflow.check_cancelled()
        task_count = (
            self.session.scalar(
                select(func.count(AgentTask.id)).where(AgentTask.run_id == self.run.id)
            )
            or 0
        )
        if task_count >= max(1, self.settings.agent_workflow_max_tasks):
            raise WorkflowLimitExceeded("Agent workflow task limit exhausted")
        estimated_input = max(1, len(json.dumps(input_json, ensure_ascii=False)) // 4)
        required = estimated_input + max(1, self.settings.agent_task_token_reserve)
        if self.run.tokens_used + required > self.run.token_budget:
            raise WorkflowLimitExceeded(
                "Agent token budget exhausted before task start"
            )
        sequence = (
            self.session.scalar(
                select(func.max(AgentTask.sequence)).where(
                    AgentTask.run_id == self.run.id
                )
            )
            or 0
        )
        task = AgentTask(
            run_id=self.run.id,
            agent_type=agent_type,
            status="running",
            sequence=sequence + 1,
            input_json=input_json,
            attempt=attempt,
            model=getattr(self.provider, "name", "mock"),
            prompt_version="multi-v2",
            started_at=utcnow(),
        )
        self.session.add(task)
        self.session.commit()
        self.session.refresh(task)
        self.emit(
            "agent.task_started",
            {
                "task_id": task.id,
                "agent_type": agent_type,
                "sequence": task.sequence,
                "attempt": attempt,
            },
        )
        return task

    def _finish_task(self, task: AgentTask, result: Any, *, serialize=None) -> None:
        payload = serialize(result) if serialize else _serialize(result)
        estimated = max(
            1,
            len(
                json.dumps(
                    {"input": task.input_json, "output": payload}, ensure_ascii=False
                )
            )
            // 4,
        )
        task.input_tokens = max(
            1, len(json.dumps(task.input_json, ensure_ascii=False)) // 4
        )
        task.output_tokens = max(1, estimated - task.input_tokens)
        actual_tokens = task.input_tokens + task.output_tokens
        if self.run.tokens_used + actual_tokens > self.run.token_budget:
            raise WorkflowLimitExceeded("Agent token budget exhausted by task output")
        task.status = "completed"
        task.output_json = payload
        task.finished_at = utcnow()
        task.latency_ms = max(
            0, int((task.finished_at - as_utc(task.started_at)).total_seconds() * 1000)
        )
        self.run.tokens_used += actual_tokens
        self.run.heartbeat_at = utcnow()
        self.session.commit()
        self.emit(
            "agent.task_completed",
            {
                "task_id": task.id,
                "agent_type": task.agent_type,
                "latency_ms": task.latency_ms,
            },
        )

    def _fail_task(self, task: AgentTask, exc: Exception) -> None:
        task.status = "failed"
        task.error = str(exc)[:1000]
        task.finished_at = utcnow()
        task.latency_ms = max(
            0, int((task.finished_at - as_utc(task.started_at)).total_seconds() * 1000)
        )
        self.session.commit()
        self.emit(
            "agent.task_failed",
            {"task_id": task.id, "agent_type": task.agent_type, "error": task.error},
        )

    def _emit_retry(self, task: AgentTask, next_attempt: int, reason: str) -> None:
        self.emit(
            "agent.task_retrying",
            {
                "task_id": task.id,
                "agent_type": task.agent_type,
                "next_attempt": next_attempt,
                "reason": reason[:300],
            },
        )

    def _is_cancelled(self) -> bool:
        try:
            self.session.refresh(self.run, attribute_names=["cancel_requested"])
        except SQLAlchemyError:
            return bool(self.run.cancel_requested)
        return bool(self.run.cancel_requested)

    def _checkpoint_workflow(self, phase: str, payload: dict[str, Any]) -> None:
        current = dict(self.run.result_json or {})
        current["workflow"] = {**payload, "phase": phase}
        self.run.result_json = current
        self.run.current_step = f"workflow:{phase}"
        self.run.heartbeat_at = utcnow()
        self.session.commit()


def _skill_prompt_context(skill: dict[str, Any]) -> str:
    name = str(skill.get("name") or "skill")
    instructions = str(skill.get("instructions") or "")
    if name != "ppt-master":
        return f"[Skill:{name}] {instructions}"
    # The upstream skill is an interactive file-producing workflow. Inside this
    # application we adapt its visual discipline to the existing HTML -> editable
    # PPTX runtime instead of copying the route/gate documentation into every LLM
    # call (which previously got truncated before the actual design guidance).
    return """[Skill:ppt-master | application adapter]
本次使用高保真 PPT Master 设计纪律：
1. 先从题材、受众和语气推导一套独特视觉概念，锁定色彩、字体、形状、图像处理和背景语言；禁止回到默认蓝紫商务模板。
2. 每页明确 page job、信息关系和 geometry signature；让几何承载因果、对比、顺序、归属或强调，不把所有要点装进同一种圆角卡片。
3. 页面之间共享母题但改变构图：全幅视觉、非对称分栏、数据焦点、流程、对比矩阵、引语留白和关系图按内容轮换；相邻页面不得同骨架。
4. 每页完整呈现标题、结论、证据或行动；资料不足时标记待补充，绝不编造数据。演讲备注补足口头解释，而不是复制页面文字。
5. 输出必须保持可编辑：文字、形状和图片均为独立元素；装饰服从阅读顺序，每页只有一个主视觉焦点。
6. 交付前检查内容深度、视觉重复、品牌一致性、文字溢出和每页创意源覆盖；任一创意页失败时必须报错，不得静默换成内置模板。"""


def _serialize(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return {"items": [_serialize_item(item) for item in value]}
    if isinstance(value, tuple):
        return {"items": [_serialize_item(item) for item in value]}
    if isinstance(value, dict):
        return value
    return {"value": str(value)}


def _serialize_item(value: Any) -> Any:
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def _outline_from_current(
    deck: DeckIR, *, target_slide_id: str | None
) -> SemanticDeckOutline:
    from ..content_ir import SlidePlan

    selected = [
        (index, slide)
        for index, slide in enumerate(deck.slides)
        if target_slide_id is None or slide.id == target_slide_id
    ]
    if not selected:
        raise ValueError("目标页不存在，无法生成工作流上下文")
    plans: list[SlidePlan] = []
    for index, slide in selected:
        texts = sorted(
            (element for element in slide.elements if element.type == "text"),
            key=lambda item: (-item.style.font_size, item.frame.y, item.frame.x),
        )
        title = texts[0].text.strip() if texts else f"第 {index + 1} 页"
        points = [item.text.strip() for item in texts[1:] if item.text.strip()][:8]
        kind = "cover" if index == 0 else "bullets"
        plans.append(
            SlidePlan(
                id=slide.id,
                kind=kind,
                title=title,
                intent="按用户要求重新组织本页"
                if target_slide_id
                else "保留内容并优化视觉表达",
                key_points=points,
            )
        )
    return SemanticDeckOutline(
        title=deck.title or plans[0].title,
        narrative="保留现有信息结构，根据本次请求进行定向优化。",
        theme_hint=str(deck.theme.get("name") or "clean_business"),
        slides=plans,
    )


def _contents_from_current(
    outline: SemanticDeckOutline, deck: DeckIR
) -> list[SlideContent]:
    slides = {slide.id: slide for slide in deck.slides}
    contents: list[SlideContent] = []
    for plan in outline.slides:
        slide = slides.get(plan.id)
        text_items = (
            sorted(
                (element for element in slide.elements if element.type == "text"),
                key=lambda item: (item.frame.y, item.frame.x),
            )
            if slide
            else []
        )
        title = text_items[0].text.strip() if text_items else plan.title
        body = [item.text.strip() for item in text_items[1:] if item.text.strip()]
        blocks = [ContentBlock(kind="bullets", items=body[:8])] if body else []
        contents.append(
            SlideContent(
                slide_id=plan.id,
                title=title or plan.title,
                blocks=blocks,
                speaker_notes=slide.notes or "" if slide else "",
            )
        )
    return contents


def _slides_missing_content(
    outline: SemanticDeckOutline, contents: list[SlideContent]
) -> set[str]:
    """Return non-cover pages that have no meaningful body information."""

    by_id = {item.slide_id: item for item in contents}
    missing: set[str] = set()
    for index, plan in enumerate(outline.slides):
        content = by_id.get(plan.id)
        meaningful = bool(
            content
            and (
                content.subtitle.strip()
                or any(
                    block.text.strip()
                    or block.value.strip()
                    or any(item.strip() for item in block.items)
                    for block in content.blocks
                )
            )
        )
        if not meaningful and not (index == 0 and plan.kind == "cover"):
            missing.add(plan.id)
    return missing


def _brief_from_current(outline: SemanticDeckOutline, request: str) -> DeckBrief:
    return DeckBrief(
        topic=outline.title,
        purpose=request[:240] or "优化现有演示文稿",
        page_count=len(outline.slides),
        constraints=["保留现有事实，只调整指定范围"],
    )


def _deck_summary(deck: DeckIR) -> str:
    from .provider import _deck_summary as provider_deck_summary

    return provider_deck_summary(deck)
