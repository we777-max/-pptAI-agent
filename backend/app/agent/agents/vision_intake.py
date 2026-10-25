from __future__ import annotations

from dataclasses import dataclass

from ...content_ir import ImageAssetAnalysis
from ..provider import AgentProvider, AgentProviderError
from ..tools import ToolExecutor


@dataclass(frozen=True)
class ImageAttachmentInput:
    """Private image reference passed only to the Vision Intake Agent."""

    id: str
    filename: str
    content_type: str
    storage_path: str
    cached_analysis: ImageAssetAnalysis | None = None


class VisionIntakeAgent:
    """One bounded multimodal boundary: image bytes enter here, conclusions leave here."""

    role = "vision_intake"

    def run(
        self,
        tools: ToolExecutor,
        provider: AgentProvider,
        images: tuple[ImageAttachmentInput, ...],
        *,
        enabled: bool,
    ) -> list[ImageAssetAnalysis]:
        tools.execute(self.role, "get_run_context", {})
        analyses: list[ImageAssetAnalysis] = []
        for index, image in enumerate(images):
            tools.execute(self.role, "get_image_attachment", {"index": index})
            if image.cached_analysis is not None:
                analysis = image.cached_analysis
            elif not enabled:
                analysis = ImageAssetAnalysis(
                    attachment_id=image.id,
                    summary="图片理解功能已关闭，未读取图片像素。",
                    suggested_usage=["请由用户说明该图片是素材、内容来源还是风格参考。"],
                    needs_confirmation=True,
                    analysis_error="AGENT_VISION_ENABLED=false",
                )
            else:
                try:
                    analysis = provider.analyze_image(
                        attachment_id=image.id,
                        filename=image.filename,
                        content_type=image.content_type,
                        storage_path=image.storage_path,
                        request_text=tools.context.request,
                    )
                except AgentProviderError as exc:
                    # A text-only configured model must not make the whole PPT task fail.
                    # The warning is persisted and streamed to the client for explicit follow-up.
                    analysis = ImageAssetAnalysis(
                        attachment_id=image.id,
                        summary=f"无法使用当前模型理解图片“{image.filename}”。",
                        suggested_usage=["请配置支持图片输入的视觉模型，或在需求中说明图片用途。"],
                        needs_confirmation=True,
                        analysis_error=str(exc)[:300],
                    )
            tools.execute(self.role, "submit_image_analysis", {"analysis": analysis.model_dump(mode="json")})
            analyses.append(analysis)
        return analyses
