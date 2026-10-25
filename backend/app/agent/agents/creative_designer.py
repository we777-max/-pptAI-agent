from __future__ import annotations

from ...content_ir import (
    CreativeSlideSource,
    SemanticDeckOutline,
    SlideContent,
    VisualSpec,
)
from ...slide_ir import DeckIR
from ..provider import AgentProvider, AgentRequest


class CreativeDesignerAgent:
    """Authors constrained HTML; execution stays inside the PPTAgent sidecar."""

    role = "creative_designer"

    def run(
        self,
        provider: AgentProvider,
        request: AgentRequest,
        current: DeckIR,
        outline: SemanticDeckOutline,
        contents: list[SlideContent],
        visual_specs: list[VisualSpec],
        *,
        asset_refs: tuple[dict[str, str], ...] = (),
    ) -> list[CreativeSlideSource]:
        content_by_id = {item.slide_id: item for item in contents}
        visual_by_id = {item.slide_id: item for item in visual_specs}
        sources: list[CreativeSlideSource] = []
        for index, slide in enumerate(outline.slides):
            sources.append(
                self.design_one(
                    request,
                    current,
                    content_by_id[slide.id],
                    visual_by_id[slide.id],
                    provider=provider,
                    index=index,
                    total=len(outline.slides),
                    asset_refs=asset_refs,
                )
            )
        return sources

    def design_one(
        self,
        request: AgentRequest,
        current: DeckIR,
        content: SlideContent,
        visual: VisualSpec,
        *,
        provider: AgentProvider,
        index: int,
        total: int,
        asset_refs: tuple[dict[str, str], ...] = (),
    ) -> CreativeSlideSource:
        return provider.design_slide_html(
            request,
            current,
            content,
            visual,
            index=index,
            total=total,
            asset_refs=asset_refs,
        )
