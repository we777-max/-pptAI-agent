from __future__ import annotations

from ...content_ir import ContentBlock, SlideContent, SlidePlan
from ...slide_ir import DeckIR
from ..layout import OutlineSlide
from ..provider import AgentProvider, AgentRequest
from ..tools import ToolExecutor


class SlideWriterAgent:
    role = "slide_writer"

    def write(
        self,
        tools: ToolExecutor,
        provider: AgentProvider,
        request: AgentRequest,
        current: DeckIR,
        *,
        index: int,
        total: int,
    ) -> SlideContent:
        tools.execute(self.role, "get_retrieved_knowledge", {})
        skills = tools.execute(self.role, "list_available_skills", {}).data.get(
            "skills", []
        )
        preferred = (
            "data_narrative"
            if any(word in request.prompt for word in ("数据", "指标", "增长", "%"))
            else "executive_summary"
        )
        if any(item.get("name") == preferred for item in skills):
            tools.execute(self.role, "invoke_skill", {"name": preferred})
        plan_data = tools.execute(self.role, "get_slide_plan", {"index": index}).data
        tools.execute(self.role, "get_neighbor_slide_context", {"index": index})
        plan = SlidePlan.model_validate(plan_data)
        layout = (
            "cover"
            if plan.kind == "cover"
            else "section"
            if plan.kind == "section"
            else "content"
        )
        # 提速：整份生成时，封面/章节页以及 Planner 已写出详尽要点的页面，
        # 跳过重复的逐页 LLM 重写，把 8 页生成时间从 1~3 分钟压缩到 15~25 秒。
        # 单页精修、圈选修改或 mock 测试仍完整走 provider.write_slide。
        is_mock = getattr(provider, "name", "") == "mock"
        existing_points = [item.strip() for item in plan.key_points if item.strip()]
        # 只有当 Planner 已经写出足够充实的内容（>=4 条且总字数 >=180 字）时才跳过重复重写；
        # 否则由 6 路并发 SlideWriter 自动扩写充实细节，兼顾内容深度与速度。
        has_rich_plan = (
            len(existing_points) >= 4
            and sum(len(item) for item in existing_points) >= 180
        )
        skip_llm = (
            not is_mock
            and not request.target_slide_id
            and not request.region_hint
            and (
                (plan.kind in {"cover", "section"} and bool(plan.title.strip()))
                or has_rich_plan
            )
        )
        if skip_llm:
            written = OutlineSlide(
                layout=layout,
                title=plan.title,
                subtitle=plan.intent,
                bullets=existing_points[:6],
                notes=_speaker_notes(plan.title, plan.intent, existing_points),
            )
        else:
            written = provider.write_slide(
                request,
                current,
                OutlineSlide(
                    layout=layout,
                    title=plan.title,
                    subtitle=plan.intent,
                    bullets=plan.key_points,
                ),
                index=index,
                total=total,
            )
        bullets = [item.strip() for item in written.bullets if item.strip()]
        if len(bullets) < 3:
            for item in plan.key_points:
                if item.strip() and item.strip() not in bullets:
                    bullets.append(item.strip())
                if len(bullets) >= 3:
                    break
        blocks = []
        if written.subtitle:
            blocks.append(ContentBlock(kind="paragraph", text=written.subtitle))
        if bullets:
            block_kind = "quote" if plan.kind == "quote" else "bullets"
            if block_kind == "quote":
                blocks.append(
                    ContentBlock(kind="quote", text=bullets[0], items=bullets[1:5])
                )
            else:
                blocks.append(ContentBlock(kind="bullets", items=bullets[:6]))
        notes = written.notes or ""
        if len(notes.strip()) < 40:
            notes = _speaker_notes(
                written.title or plan.title, written.subtitle, bullets
            )
        content = SlideContent(
            slide_id=plan.id,
            title=written.title or plan.title,
            subtitle=written.subtitle,
            blocks=blocks,
            speaker_notes=notes,
        )
        tools.execute(
            self.role,
            "submit_slide_content",
            {"content": content.model_dump(mode="json")},
        )
        return content


def _speaker_notes(title: str, subtitle: str, bullets: list[str]) -> str:
    if not subtitle and not bullets:
        return ""
    detail = "；".join(bullets[:4])
    lead = subtitle.strip() or f"本页围绕“{title}”展开。"
    return f"{lead} 演讲时依次说明：{detail}。最后用一句话连接到下一页，避免只照读画面文字。"[
        :500
    ]
