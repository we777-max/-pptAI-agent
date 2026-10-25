from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AgentSkill

AGENT_ROLES = (
    "planner",
    "slide_writer",
    "visual_director",
    "creative_designer",
    "reviewer",
)


def _skill(
    name: str,
    description: str,
    instructions: str,
    roles: list[str],
    *,
    category: str,
    when_to_use: str,
    keywords: list[str],
    recommended: bool = False,
) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "instructions": instructions,
        "roles": roles,
        "category": category,
        "when_to_use": when_to_use,
        "keywords": keywords,
        "recommended": recommended,
    }


SKILL_CATALOG = (
    _skill(
        "outline_storytelling",
        "把零散需求整理成有起承转合的演示大纲。",
        "先明确受众、决策目标和核心矛盾，再按问题、洞察、方案、证据、行动组织页面；每页只承担一个信息任务，标题必须表达观点。",
        ["planner"],
        category="策划",
        when_to_use="创建整套演示文稿或重构故事线时。",
        keywords=["ppt", "演示", "汇报", "方案", "大纲", "故事线"],
        recommended=True,
    ),
    _skill(
        "brand_consistency",
        "根据品牌资产约束颜色、字体、Logo 与语言风格。",
        "优先使用已启用品牌资产；缺失时不臆造品牌规范。逐页检查颜色、字体、图形语言、Logo安全区和文案语气，发现冲突时明确指出。",
        ["visual_director", "creative_designer", "reviewer"],
        category="品牌",
        when_to_use="存在品牌资产、企业模板或统一视觉要求时。",
        keywords=["品牌", "logo", "字体", "颜色", "规范", "企业"],
        recommended=True,
    ),
    _skill(
        "visual_hierarchy",
        "强化标题、重点和阅读顺序，减少页面噪声。",
        "一页一个主结论；用字号、位置、对比和留白建立阅读顺序；正文控制在3到6个要点；装饰不得争夺注意力。",
        ["visual_director", "creative_designer", "reviewer"],
        category="视觉",
        when_to_use="所有需要排版、视觉设计或视觉审查的PPT任务。",
        keywords=["视觉", "排版", "设计", "层级", "美化"],
        recommended=True,
    ),
    _skill(
        "executive_summary",
        "为管理层生成结论先行、可决策的摘要。",
        "先给结论和业务影响，再给证据与建议；避免过程性赘述；明确下一步、负责人和决策边界。",
        ["planner", "slide_writer"],
        category="内容",
        when_to_use="管理层汇报、经营复盘、决策会和高管摘要。",
        keywords=["管理层", "领导", "决策", "经营", "汇报", "总结"],
        recommended=True,
    ),
    _skill(
        "data_narrative",
        "把数据事实转成观点、证据与行动建议。",
        "不得编造数字；区分事实与推断；每个关键数字说明口径、时间和来源；图表标题直接写出趋势或差异结论。",
        ["planner", "slide_writer", "reviewer"],
        category="数据",
        when_to_use="材料包含指标、趋势、对比、增长率或调查数据时。",
        keywords=["数据", "指标", "增长", "趋势", "同比", "环比", "%", "图表"],
        recommended=True,
    ),
    _skill(
        "business-report",
        "生成逻辑紧凑、结论先行的商务工作汇报。",
        "采用目标与现状、关键进展、问题与原因、解决方案、下一步行动的结构。每项行动写清结果、时间和责任，不用空泛口号。",
        ["planner", "slide_writer"],
        category="场景",
        when_to_use="周报、月报、季度汇报、项目汇报和工作总结。",
        keywords=["工作汇报", "周报", "月报", "季度", "项目进展", "复盘"],
    ),
    _skill(
        "pitch-deck",
        "构建面向投资人或合作方的融资路演叙事。",
        "围绕机会、痛点、产品、市场、商业模式、壁垒、进展、团队、预测和诉求展开。所有市场与经营数字必须能追溯来源，不用未经证明的行业第一。",
        ["planner", "slide_writer", "reviewer"],
        category="场景",
        when_to_use="融资路演、商业计划书和投资人沟通。",
        keywords=["融资", "路演", "投资人", "商业计划", "市场规模", "商业模式"],
    ),
    _skill(
        "product-launch",
        "围绕用户价值设计产品发布会节奏。",
        "先制造场景张力，再揭示产品主张，随后用关键能力、演示证据、用户收益和行动号召推进。避免功能清单式堆砌。",
        ["planner", "slide_writer", "creative_designer"],
        category="场景",
        when_to_use="新品发布、产品介绍、功能发布和市场宣讲。",
        keywords=["产品发布", "新品", "发布会", "产品介绍", "功能", "用户价值"],
    ),
    _skill(
        "consulting-storyline",
        "使用咨询式金字塔结构组织复杂分析。",
        "先给核心答案，再用互不重叠且完整的分论点支撑；每页采用观点标题；区分事实、判断与建议，并让页面之间形成因果链。",
        ["planner", "slide_writer", "reviewer"],
        category="策划",
        when_to_use="战略分析、咨询报告、诊断方案和复杂问题拆解。",
        keywords=["咨询", "战略", "诊断", "分析", "金字塔", "解决方案"],
    ),
    _skill(
        "academic-defense",
        "组织结构严谨、证据充分的论文答辩演示。",
        "按研究背景、问题、方法、结果、贡献、局限与展望组织内容；方法和结果保持可验证；避免把相关性写成因果。",
        ["planner", "slide_writer", "reviewer"],
        category="场景",
        when_to_use="毕业答辩、学术汇报、开题和研究成果展示。",
        keywords=["答辩", "论文", "学术", "研究", "开题", "实验"],
    ),
    _skill(
        "teaching-courseware",
        "把知识内容转成便于理解和记忆的教学课件。",
        "先定义学习目标，再按概念、示例、练习、反馈和总结组织；控制单页认知负荷；抽象概念优先配图解和对比例子。",
        ["planner", "slide_writer", "visual_director"],
        category="场景",
        when_to_use="课程课件、培训材料、知识讲解和教学演示。",
        keywords=["课件", "教学", "课程", "培训", "学习", "讲解"],
    ),
    _skill(
        "layout-variety",
        "在统一视觉语言下增加构图和页面节奏变化。",
        "相邻页面避免相同骨架；在全幅主视觉、错位分栏、数据焦点、流程叙事、对比矩阵和留白陈述之间按内容切换；变化服务信息，不做无意义装饰。",
        ["visual_director", "creative_designer", "reviewer"],
        category="视觉",
        when_to_use="页面模板重复、设计死板或用户明确要求更有创意时。",
        keywords=["创意", "死板", "模板", "元素", "风格", "构图", "版式"],
    ),
    _skill(
        "visual-concept",
        "为整套PPT建立可持续的视觉概念和母题。",
        "从主题提炼一个可描述的视觉隐喻，定义色彩、形状、图像处理、图表语言和版式节奏；每页延续母题但不机械复制同一模板。",
        ["visual_director", "creative_designer"],
        category="视觉",
        when_to_use="发布会、品牌提案、创意演示和需要鲜明风格的任务。",
        keywords=["设计思想", "视觉概念", "创意", "风格", "发布会", "品牌提案"],
    ),
    _skill(
        "source-grounding",
        "保证演示中的事实、数字和引用可以追溯。",
        "只使用用户材料、知识库或明确标注的外部来源；缺失信息标记待确认；每个关键数字保留口径、日期和来源，不把推断表述为事实。",
        ["planner", "slide_writer", "reviewer"],
        category="质量",
        when_to_use="正式汇报、研究、融资、数据分析和高风险陈述。",
        keywords=["来源", "引用", "事实", "正式", "报告", "数据", "可信"],
    ),
    _skill(
        "slide-quality-review",
        "从内容、视觉、品牌和证据四个维度审核整套PPT。",
        "检查需求覆盖、观点标题、页面重复、文字负荷、视觉层级、品牌一致性、数据来源和行动闭环；只要求返工存在明确问题的页面。",
        ["reviewer"],
        category="质量",
        when_to_use="交付前审校或用户要求提高完成度时。",
        keywords=["审核", "检查", "质量", "交付", "优化", "完善"],
    ),
)

BUILTIN_SKILL_NAMES = {
    "outline_storytelling",
    "brand_consistency",
    "visual_hierarchy",
    "executive_summary",
    "data_narrative",
}


def _metadata(item: dict[str, Any], *, path: str | None = None) -> dict[str, Any]:
    value = {
        "category": item.get("category", "自定义"),
        "when_to_use": item.get("when_to_use", ""),
        "keywords": list(item.get("keywords") or []),
        "recommended": bool(item.get("recommended", False)),
        "model_invocable": bool(item.get("model_invocable", True)),
        "user_invocable": bool(item.get("user_invocable", True)),
    }
    if path:
        value["path"] = path
    return {"type": "object", "additionalProperties": False, "x-skill": value}


def seed_builtin_skills(session: Session) -> None:
    existing = {row.name: row for row in session.scalars(select(AgentSkill)).all()}
    changed = False
    for item in SKILL_CATALOG:
        if item["name"] not in BUILTIN_SKILL_NAMES:
            continue
        row = existing.get(item["name"])
        if row is None:
            session.add(
                AgentSkill(
                    name=item["name"],
                    description=item["description"],
                    instructions=item["instructions"],
                    input_schema_json=_metadata(item),
                    allowed_roles_json=item["roles"],
                    enabled=True,
                    source="builtin",
                )
            )
        elif row.source == "builtin":
            row.description = item["description"]
            row.instructions = item["instructions"]
            row.input_schema_json = _metadata(item)
            row.allowed_roles_json = item["roles"]
        else:
            continue
        changed = True
    if changed:
        session.commit()
    sync_filesystem_skills(session)


def skill_catalog(session: Session) -> list[dict[str, Any]]:
    seed_builtin_skills(session)
    installed = {
        row.name: row
        for row in session.scalars(select(AgentSkill).order_by(AgentSkill.name)).all()
    }
    result = []
    for item in SKILL_CATALOG:
        row = installed.get(item["name"])
        result.append(
            {
                "name": item["name"],
                "description": item["description"],
                "category": item["category"],
                "when_to_use": item["when_to_use"],
                "keywords": item["keywords"],
                "allowed_roles": item["roles"],
                "recommended": item["recommended"],
                "installed": row is not None,
                "enabled": bool(row.enabled) if row else False,
                "skill_id": row.id if row else None,
                "source": row.source if row else "catalog",
            }
        )
    return result


def install_catalog_skill(session: Session, name: str) -> AgentSkill | None:
    item = next((entry for entry in SKILL_CATALOG if entry["name"] == name), None)
    if item is None:
        return None
    row = session.scalar(select(AgentSkill).where(AgentSkill.name == name))
    if row is None:
        row = AgentSkill(
            name=item["name"],
            description=item["description"],
            instructions=item["instructions"],
            input_schema_json=_metadata(item),
            allowed_roles_json=item["roles"],
            enabled=True,
            source="builtin" if name in BUILTIN_SKILL_NAMES else "catalog",
        )
        session.add(row)
    else:
        row.enabled = True
        if row.source in {"builtin", "catalog"}:
            row.description = item["description"]
            row.instructions = item["instructions"]
            row.input_schema_json = _metadata(item)
            row.allowed_roles_json = item["roles"]
    session.commit()
    session.refresh(row)
    return row


def recommend_catalog_skills(
    session: Session, query: str, *, limit: int = 5
) -> list[dict[str, Any]]:
    normalized = query.lower().strip()
    rows = skill_catalog(session)
    scored: list[tuple[int, dict[str, Any]]] = []
    for row in rows:
        score = 2 if row["recommended"] else 0
        for keyword in row["keywords"]:
            if keyword.lower() in normalized:
                score += 5
        for token in _terms(normalized):
            if (
                token
                in f"{row['name']} {row['description']} {row['when_to_use']}".lower()
            ):
                score += 1
        if score > 0:
            scored.append((score, row))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
    return [{**item, "match_score": score} for score, item in scored[:limit]]


def enabled_skill_context(
    session: Session, *, roles: set[str] | None = None
) -> list[dict[str, Any]]:
    skills = session.scalars(
        select(AgentSkill).where(AgentSkill.enabled.is_(True)).order_by(AgentSkill.name)
    ).all()
    payload = []
    for skill in skills:
        allowed = set(skill.allowed_roles_json or [])
        if roles and not allowed.intersection(roles):
            continue
        metadata = (skill.input_schema_json or {}).get("x-skill", {})
        payload.append(
            {
                "id": skill.id,
                "name": skill.name,
                "description": skill.description,
                "instructions": skill.instructions,
                "allowed_roles": list(allowed),
                "source": skill.source,
                "category": metadata.get("category", "自定义"),
                "when_to_use": metadata.get("when_to_use", ""),
                "keywords": metadata.get("keywords", []),
                "model_invocable": metadata.get("model_invocable", True),
                "user_invocable": metadata.get("user_invocable", True),
            }
        )
    return payload


def select_skills_for_request(
    skills: list[dict[str, Any]],
    prompt: str,
    *,
    limit: int = 6,
    preferred_names: list[str] | tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    normalized = prompt.lower()
    scored: list[tuple[int, dict[str, Any]]] = []
    always = {"outline_storytelling", "visual_hierarchy", "slide-quality-review"}
    by_name = {item["name"]: item for item in skills}
    selected = [
        by_name[name]
        for name in dict.fromkeys(preferred_names)
        if name in by_name and by_name[name].get("user_invocable", True)
    ][:limit]
    if preferred_names:
        return selected
    selected_names = {item["name"] for item in selected}
    for item in skills:
        if item["name"] in selected_names:
            continue
        if not item.get("model_invocable", True):
            continue
        score = 2 if item["name"] in always else 0
        for keyword in item.get("keywords") or []:
            if str(keyword).lower() in normalized:
                score += 5
        for term in _terms(normalized):
            if term in f"{item['description']} {item.get('when_to_use', '')}".lower():
                score += 1
        if score > 0:
            scored.append((score, item))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
    selected.extend(item for _, item in scored[: max(0, limit - len(selected))])
    return selected


def sync_filesystem_skills(session: Session) -> None:
    project_root = Path(__file__).resolve().parents[3]
    roots = [
        project_root / ".dsh" / "skills",
        project_root / ".agents" / "skills",
        Path.home() / ".codex" / "skills",
    ]
    changed = False
    for root in roots:
        if not root.is_dir():
            continue
        candidates = list(root.glob("*.md")) + list(root.glob("*/SKILL.md"))
        for path in candidates:
            parsed = _parse_skill_file(path)
            if not parsed:
                continue
            row = session.scalar(
                select(AgentSkill).where(AgentSkill.name == parsed["name"])
            )
            if row is None:
                session.add(
                    AgentSkill(
                        name=parsed["name"],
                        description=parsed["description"],
                        instructions=parsed["instructions"],
                        input_schema_json=_metadata(parsed, path=str(path)),
                        allowed_roles_json=parsed["roles"],
                        enabled=True,
                        source="filesystem",
                    )
                )
            elif row.source == "filesystem":
                row.description = parsed["description"]
                row.instructions = parsed["instructions"]
                row.input_schema_json = _metadata(parsed, path=str(path))
                row.allowed_roles_json = parsed["roles"]
            else:
                continue
            changed = True
    if changed:
        session.commit()


def _parse_skill_file(path: Path) -> dict[str, Any] | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    match = re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n?(.*)$", raw, re.DOTALL)
    if not match:
        return None
    fields = _frontmatter_fields(match.group(1))
    name = fields.get(
        "name", path.parent.name if path.name == "SKILL.md" else path.stem
    )
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name or ""):
        return None
    description = fields.get("description", "").strip()
    instructions = match.group(2).strip()
    if not description or not instructions:
        return None
    roles = _inline_list(fields.get("allowed-roles", "")) or list(AGENT_ROLES)
    roles = [role for role in roles if role in AGENT_ROLES]
    return {
        "name": name,
        "description": description,
        "instructions": instructions,
        "roles": roles or ["planner"],
        "category": fields.get("category", "项目技能"),
        "when_to_use": fields.get("when-to-use", ""),
        "keywords": _inline_list(fields.get("keywords", "")),
        "model_invocable": fields.get("disable-model-invocation", "false").lower()
        not in {"true", "yes", "1"},
        "user_invocable": fields.get("user-invocable", "true").lower()
        not in {"false", "no", "0"},
    }


def _frontmatter_fields(block: str) -> dict[str, str]:
    """Parse the small YAML subset used by skills, including folded text fields."""

    lines = block.splitlines()
    fields: dict[str, str] = {}
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line or line[0].isspace() or ":" not in line:
            index += 1
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if value in {">", "|"}:
            parts: list[str] = []
            index += 1
            while index < len(lines) and (
                not lines[index] or lines[index][0].isspace()
            ):
                stripped = lines[index].strip()
                if stripped:
                    parts.append(stripped)
                index += 1
            fields[key] = (" " if value == ">" else "\n").join(parts)
            continue
        fields[key] = value.strip("\"'")
        index += 1
    return fields


def _inline_list(value: str) -> list[str]:
    return [
        item.strip().strip("\"'")
        for item in value.strip().strip("[]").split(",")
        if item.strip()
    ]


def _terms(value: str) -> set[str]:
    ascii_terms = re.findall(r"[a-z0-9%]+", value.lower())
    chinese = "".join(re.findall(r"[\u4e00-\u9fff]", value))
    chinese_terms = [chinese[index : index + 2] for index in range(len(chinese) - 1)]
    return set(ascii_terms + chinese_terms)
