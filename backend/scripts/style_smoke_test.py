from __future__ import annotations

import json
from pathlib import Path

from app.agent.agents.visual_director import VisualDirectorAgent
from app.agent.layout import DeckOutline, OutlineSlide, apply_visual_specs, build_deck
from app.agent.tools import ToolContext, ToolExecutor, build_tool_registry
from app.content_ir import ContentBlock, SemanticDeckOutline, SlideContent, SlidePlan
from app.render.pptx import render_deck_to_pptx
from app.slide_ir import DeckIR, SlideIR

CASES = {
    "ai_chip_launch": {
        "prompt": "为端侧 AI 芯片做一份 7 页产品发布会，深海蓝赛博科技感，强调技术路径、真实应用和商业落地",
        "title": "端侧智能，进入实时响应时代",
        "slides": [
            (
                "端侧智能，进入实时响应时代",
                "从云端依赖走向本地协同",
                ["更低延迟", "更强隐私", "更稳定体验"],
            ),
            (
                "体验瓶颈正在从算力转向响应链路",
                "用户感知的是等待、断网和数据边界",
                [
                    "云端往返放大交互延迟",
                    "弱网环境让关键功能不可用",
                    "敏感数据外发增加合规成本",
                ],
            ),
            (
                "芯片价值由三条技术路径共同兑现",
                "算力、能效与工具链必须同步优化",
                [
                    "异构计算承载不同模型负载",
                    "内存调度降低数据搬运开销",
                    "编译工具把模型快速部署到设备",
                ],
            ),
            (
                "四类场景最先形成可感知收益",
                "先攻克高频且对时延敏感的任务",
                [
                    "实时会议摘要与翻译",
                    "离线图像和视频增强",
                    "本地知识助手",
                    "工业设备异常识别",
                ],
            ),
            (
                "验证不只看峰值算力",
                "评估体系要覆盖体验、成本与稳定性",
                [
                    "端到端响应时间",
                    "单位任务能耗",
                    "持续负载下的稳定性",
                    "模型适配周期；真实数据待压测补充",
                ],
            ),
            (
                "商业化从样板客户走向规模复制",
                "产品、开发者与渠道并行推进",
                [
                    "联合头部客户定义标杆场景",
                    "提供可复用模型与 SDK",
                    "建立设备厂商认证体系",
                ],
            ),
            (
                "下一步：用三个真实场景完成闭环",
                "以可演示、可测量、可复制作为发布门槛",
                [
                    "锁定场景和成功指标",
                    "完成联合验证与材料沉淀",
                    "形成量产节奏与责任人",
                ],
            ),
        ],
    },
    "luxury_fragrance": {
        "prompt": "为高端香水品牌做一份 7 页新品提案，奢华杂志大片风，强调品牌故事、香调体验和上市仪式感",
        "title": "夜色之后，气味成为记忆",
        "slides": [
            (
                "夜色之后，气味成为记忆",
                "一款以城市雨夜为灵感的限定香氛",
                ["克制", "神秘", "余韵"],
            ),
            (
                "新品不是另一支香水，而是一段可收藏的时刻",
                "品牌机会来自情绪记忆而非功能比较",
                [
                    "以城市雨夜建立独特意象",
                    "让包装、空间与传播共享同一叙事",
                    "用限量机制强化收藏价值",
                ],
            ),
            (
                "目标人群购买的是审美身份",
                "她们重视故事完整度与线下体验",
                [
                    "关注独立设计和文化表达",
                    "愿意为稀缺体验支付溢价",
                    "传播更依赖真实品味圈层",
                ],
            ),
            (
                "香调像一场由冷到暖的镜头推进",
                "前中后调形成清晰情绪转场",
                [
                    "前调：湿润空气与清冽柑橘",
                    "中调：鸢尾与黑茶的安静距离",
                    "后调：木质与琥珀留下温度",
                ],
            ),
            (
                "包装把雨夜折叠成一件桌面雕塑",
                "材质、开合与光线共同制造仪式",
                [
                    "深色半透玻璃形成夜色层次",
                    "窄金线只用于关键边缘",
                    "开启路径设计为缓慢揭示",
                ],
            ),
            (
                "上市节奏围绕一次夜间首映展开",
                "每个触点只讲同一个核心意象",
                [
                    "预热：声音与局部材质悬念",
                    "首发：沉浸空间和调香师叙事",
                    "延续：收藏者故事与限定编号",
                ],
            ),
            (
                "用一致而克制的体验建立长期资产",
                "从一次新品传播沉淀为品牌视觉章节",
                [
                    "确认最终香调与视觉母题",
                    "完成门店与数字内容联调",
                    "建立复购和口碑观察机制",
                ],
            ),
        ],
    },
    "green_city": {
        "prompt": "制作一份 7 页森林生态与低碳城市报告，自然纪录片风，强调系统关系、行动路线和可持续指标",
        "title": "让城市重新成为生态系统的一部分",
        "slides": [
            (
                "让城市重新成为生态系统的一部分",
                "从单点绿化转向水、能、碳与生物多样性协同",
                ["连接", "修复", "共生"],
            ),
            (
                "城市生态问题彼此相连，不能逐项补丁",
                "热岛、雨洪与栖息地破碎具有共同空间根因",
                [
                    "硬化地表削弱自然蓄水能力",
                    "孤立绿地无法形成物种通道",
                    "高能耗空间进一步放大热环境",
                ],
            ),
            (
                "一张生态网络图取代零散项目清单",
                "蓝绿基础设施承担多重公共价值",
                [
                    "河道与湿地形成雨洪缓冲",
                    "公园和街道树冠连接栖息地",
                    "建筑屋顶与社区花园补足节点",
                ],
            ),
            (
                "指标体系同时观察环境与人的感受",
                "结果必须能够持续监测和比较",
                [
                    "树冠覆盖与连通性",
                    "雨水就地消纳能力",
                    "公共空间热舒适",
                    "社区可达性；基线数据待实测",
                ],
            ),
            (
                "三阶段路线先连点，再成网，最终共治",
                "工程建设与社区运营同步推进",
                [
                    "近期：识别高风险断点",
                    "中期：建设示范生态廊道",
                    "长期：纳入规划和运维机制",
                ],
            ),
            (
                "协同治理决定项目能否长期有效",
                "每类参与方承担不同的持续责任",
                [
                    "政府提供规划和数据底座",
                    "企业参与建设与绩效披露",
                    "社区负责日常观察和反馈",
                    "研究机构持续评估生态效果",
                ],
            ),
            (
                "下一步从一个可测量的街区开始",
                "用一年形成可复制的技术与治理样板",
                [
                    "确定基线和年度目标",
                    "完成空间、预算与责任协同",
                    "按季度公开监测结果并迭代",
                ],
            ),
        ],
    },
}


KINDS = ("cover", "bullets", "timeline", "image_text", "stat", "two_column", "summary")


def _build_case(name: str, case: dict, output_dir: Path) -> dict:
    plans = []
    contents = []
    outline_slides = []
    current_slides = []
    for index, (title, subtitle, bullets) in enumerate(case["slides"]):
        slide_id = f"slide-{index + 1}"
        plans.append(
            SlidePlan(
                id=slide_id,
                kind=KINDS[index],
                title=title,
                intent=subtitle,
                key_points=bullets,
            )
        )
        notes = (
            f"本页先说明“{title}”的核心判断，再解释{subtitle}。"
            f"讲解时依次展开{'、'.join(bullets)}，并用一句话连接到下一页。"
        )
        contents.append(
            SlideContent(
                slide_id=slide_id,
                title=title,
                subtitle=subtitle,
                blocks=[
                    ContentBlock(kind="paragraph", text=subtitle),
                    ContentBlock(kind="bullets", items=bullets),
                ],
                speaker_notes=notes,
            )
        )
        outline_slides.append(
            OutlineSlide(
                layout="cover" if index == 0 else "content",
                title=title,
                subtitle=subtitle,
                bullets=bullets,
                notes=notes,
            )
        )
        current_slides.append(SlideIR(id=slide_id))

    semantic = SemanticDeckOutline(
        title=case["title"],
        narrative="从问题与洞察推进到方案、证据和行动闭环。",
        slides=plans,
    )
    context = ToolContext(
        run_id=f"smoke-{name}",
        request=case["prompt"],
        deck_summary="空白演示文稿",
    )
    specs = VisualDirectorAgent().run(
        ToolExecutor(build_tool_registry(), context), semantic, contents
    )
    deck = apply_visual_specs(
        build_deck(
            DeckOutline(title=case["title"], slides=outline_slides),
            DeckIR(
                deck_id=f"smoke-{name}",
                title=case["title"],
                slides=current_slides,
            ),
            generated_by="style-smoke-test",
        ),
        specs,
    )
    output_path = output_dir / f"{name}.pptx"
    render_deck_to_pptx(deck, output_path)
    return {
        "file": str(output_path.resolve()),
        "bytes": output_path.stat().st_size,
        "style": specs[0].style_family,
        "theme": specs[0].theme,
        "compositions": sorted({item.composition for item in specs}),
        "templates": sorted({item.template for item in specs}),
        "content_units": sum(
            len(block.items) + int(bool(block.text))
            for content in contents
            for block in content.blocks
        ),
    }


def main() -> None:
    output_dir = Path("data/style-smoke")
    output_dir.mkdir(parents=True, exist_ok=True)
    report = {name: _build_case(name, case, output_dir) for name, case in CASES.items()}
    signatures = {
        (item["style"], item["theme"], tuple(item["compositions"]))
        for item in report.values()
    }
    if len(signatures) != len(CASES):
        raise RuntimeError("style smoke test failed: prompts collapsed to one style")
    if any(len(item["compositions"]) < 5 for item in report.values()):
        raise RuntimeError("style smoke test failed: composition diversity is too low")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
