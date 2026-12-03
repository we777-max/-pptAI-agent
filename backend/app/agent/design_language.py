from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StyleProfile:
    """A deterministic deck-wide visual identity derived from the user's brief."""

    id: str
    theme: str
    keywords: tuple[str, ...]
    palette: dict[str, str]
    display_font: str
    body_font: str
    art_direction: str
    shape_language: str
    background_treatment: str
    image_treatment: str
    compositions: tuple[str, ...]


STYLE_PROFILES: tuple[StyleProfile, ...] = (
    StyleProfile(
        id="neo_tech",
        theme="neo_tech",
        keywords=(
            "科技",
            "ai",
            "人工智能",
            "赛博",
            "未来",
            "数字化",
            "芯片",
            "深色科技",
        ),
        palette={
            "background": "#06131F",
            "ink": "#F2FBFF",
            "body": "#B6CAD8",
            "muted": "#6F8DA1",
            "accent": "#35D0FF",
            "secondary": "#8B5CF6",
            "surface": "#0D2638",
        },
        display_font="Microsoft YaHei",
        body_font="Microsoft YaHei",
        art_direction="深海蓝数字界面；发光数据轨迹、技术剖面与高对比关键数字，不使用通用商务卡片墙",
        shape_language="细线轨道、切角面板、圆环与坐标网格",
        background_treatment="暗色分层场域，局部冷光，不使用整页同质渐变",
        image_treatment="冷色叠色、局部放大、界面式标注",
        compositions=(
            "cinematic",
            "data_story",
            "asymmetric_grid",
            "radial_map",
            "split_focus",
        ),
    ),
    StyleProfile(
        id="editorial_luxury",
        theme="editorial_luxury",
        keywords=(
            "奢华",
            "高端",
            "精品",
            "时尚",
            "珠宝",
            "香水",
            "艺术展",
            "luxury",
            "premium",
            "杂志",
        ),
        palette={
            "background": "#F4EFE7",
            "ink": "#191512",
            "body": "#514840",
            "muted": "#8B7C70",
            "accent": "#B8893D",
            "secondary": "#7A1F3D",
            "surface": "#E7DED2",
        },
        display_font="Noto Serif CJK SC",
        body_font="Microsoft YaHei",
        art_direction="高级杂志编辑设计；克制金色、戏剧化裁切、超大衬线标题和留白形成奢华感",
        shape_language="细金线、窄边框、偏心构图与大尺度文字",
        background_treatment="暖象牙纸面，使用块面和留白建立层次",
        image_treatment="电影式裁切、低饱和暖调、局部细框",
        compositions=(
            "cinematic",
            "quote_focus",
            "editorial",
            "split_focus",
            "minimal_statement",
        ),
    ),
    StyleProfile(
        id="playful_pop",
        theme="playful_pop",
        keywords=(
            "活泼",
            "年轻",
            "青春",
            "儿童",
            "亲子",
            "卡通",
            "有趣",
            "潮流",
            "pop",
            "可爱",
        ),
        palette={
            "background": "#FFF8EE",
            "ink": "#25213A",
            "body": "#514B65",
            "muted": "#827A96",
            "accent": "#FF5A5F",
            "secondary": "#2EC4B6",
            "surface": "#FFE7C7",
        },
        display_font="Microsoft YaHei",
        body_font="Microsoft YaHei",
        art_direction="明快波普插画感；大胆色块、贴纸式标签与跳跃比例，保持一页一个信息焦点",
        shape_language="圆润几何、胶囊标签、弧线和错位色块",
        background_treatment="奶油底色配局部高饱和色场，页面节奏明快",
        image_treatment="高饱和裁切、圆角或自由轮廓、贴纸式描边",
        compositions=(
            "asymmetric_grid",
            "hero_visual",
            "radial_map",
            "comparison_matrix",
            "process_flow",
        ),
    ),
    StyleProfile(
        id="organic_nature",
        theme="organic_nature",
        keywords=(
            "环保",
            "可持续",
            "自然",
            "生态",
            "森林",
            "农业",
            "健康",
            "疗愈",
            "绿色",
            "低碳",
        ),
        palette={
            "background": "#F1F0E5",
            "ink": "#24352B",
            "body": "#536259",
            "muted": "#7B887F",
            "accent": "#2F7D5B",
            "secondary": "#D8894B",
            "surface": "#DDE6D7",
        },
        display_font="Noto Serif CJK SC",
        body_font="Microsoft YaHei",
        art_direction="自然纪录片与可持续报告结合；有机曲线、土壤色与生态关系图替代标准商务框",
        shape_language="叶脉曲线、柔和有机轮廓、环形关系与自然留白",
        background_treatment="米灰纸张质感与绿色分区，避免纯白底",
        image_treatment="自然光、低饱和、全幅环境照片或显微纹理",
        compositions=(
            "hero_visual",
            "radial_map",
            "process_flow",
            "split_focus",
            "quote_focus",
        ),
    ),
    StyleProfile(
        id="oriental_classic",
        theme="oriental_classic",
        keywords=(
            "古典",
            "国风",
            "中式",
            "东方",
            "水墨",
            "宋式",
            "非遗",
            "传统文化",
            "茶",
            "诗词",
        ),
        palette={
            "background": "#F5EBD7",
            "ink": "#2C241C",
            "body": "#5B4939",
            "muted": "#8A745F",
            "accent": "#9B2C2C",
            "secondary": "#2F6B5F",
            "surface": "#E7D5B5",
        },
        display_font="Noto Serif CJK SC",
        body_font="Noto Serif CJK SC",
        art_direction="宋式书卷与现代信息设计结合；朱砂点睛、轴线留白和长卷式叙事，避免仿古边框堆砌",
        shape_language="细墨线、印章色块、折扇弧线与长卷分区",
        background_treatment="宣纸暖底与不规则墨色留白",
        image_treatment="水墨化裁切、留白嵌图、低饱和暖色",
        compositions=(
            "minimal_statement",
            "editorial",
            "split_focus",
            "process_flow",
            "quote_focus",
        ),
    ),
    StyleProfile(
        id="academic_editorial",
        theme="academic_editorial",
        keywords=(
            "学术",
            "研究",
            "论文",
            "答辩",
            "实验",
            "医疗",
            "医药",
            "科学",
            "教育研究",
        ),
        palette={
            "background": "#F6F8FB",
            "ink": "#18283D",
            "body": "#40536A",
            "muted": "#75869B",
            "accent": "#1E4D8F",
            "secondary": "#C94C4C",
            "surface": "#E5ECF5",
        },
        display_font="Noto Serif CJK SC",
        body_font="Microsoft YaHei",
        art_direction="学术期刊信息图风格；清晰证据链、图注和方法结构，避免行政汇报模板",
        shape_language="图注线、实验流程、坐标框与论文式分栏",
        background_treatment="冷白纸面配蓝灰信息带，强调证据层级",
        image_treatment="保真科研图、清晰图注、局部放大框",
        compositions=(
            "editorial",
            "data_story",
            "comparison_matrix",
            "process_flow",
            "split_focus",
        ),
    ),
    StyleProfile(
        id="soft_gradient",
        theme="soft_gradient",
        keywords=("柔和", "清新", "温暖", "渐变", "女性", "生活方式", "治愈", "soft"),
        palette={
            "background": "#F5F1FF",
            "ink": "#2D2455",
            "body": "#625A7A",
            "muted": "#8A82A1",
            "accent": "#7C3AED",
            "secondary": "#EC4899",
            "surface": "#E9DFFF",
        },
        display_font="Microsoft YaHei",
        body_font="Microsoft YaHei",
        art_direction="轻盈生活方式编辑设计；柔和色雾、细腻留白与局部大图形成舒展节奏",
        shape_language="柔和圆角、半透明色片与细曲线",
        background_treatment="浅色雾面分区，不使用重复卡片阵列",
        image_treatment="柔光、低对比、圆角或全幅裁切",
        compositions=(
            "hero_visual",
            "asymmetric_grid",
            "quote_focus",
            "split_focus",
            "minimal_statement",
        ),
    ),
    StyleProfile(
        id="dark_business",
        theme="dark_business",
        keywords=("深色", "暗色", "黑金", "夜间", "沉稳", "dark"),
        palette={
            "background": "#07111F",
            "ink": "#F8FAFC",
            "body": "#C3D0DF",
            "muted": "#8FA3B8",
            "accent": "#14B8A6",
            "secondary": "#F59E0B",
            "surface": "#10263A",
        },
        display_font="Microsoft YaHei",
        body_font="Microsoft YaHei",
        art_direction="沉稳深色商业叙事；高亮数字、低亮度结构面和少量暖色重点形成决策感",
        shape_language="深色分区、精细线框、数据光点与硬朗切面",
        background_treatment="近黑蓝底配局部层次面，保持足够文字对比",
        image_treatment="低饱和冷调、局部暖色标注、强明暗裁切",
        compositions=(
            "data_story",
            "cinematic",
            "split_focus",
            "comparison_matrix",
            "minimal_statement",
        ),
    ),
    StyleProfile(
        id="defense_corp",
        theme="defense_corp",
        keywords=(
            "答辩",
            "毕业答辩",
            "课程答辩",
            "实训",
            "企业蓝",
            "企业答辩",
            "工程汇报",
            "项目答辩",
            "答辩蓝",
        ),
        palette={
            "background": "#F6F8FC",
            "ink": "#0B1736",
            "body": "#374151",
            "muted": "#6B7280",
            "accent": "#2856D6",
            "secondary": "#0EA5E9",
            "surface": "#FFFFFF",
        },
        display_font="Microsoft YaHei",
        body_font="Microsoft YaHei",
        art_direction="企业级深海蓝答辩风；深蓝科技封面配浅灰白高密度圆角卡片正文、顶部蓝青色带与清晰编号体系，专为答辩与工程技术汇报打造",
        shape_language="深蓝封面主视觉、浅蓝胶囊标签、白底细边框卡片、深色流程条与清晰分隔线",
        background_treatment="封面深海蓝 (#0B1736)，正文浅灰白 (#F6F8FC) 配纯白卡片形成高对比阅读层次",
        image_treatment="清晰界面截图配规范图注、零拉伸畸变",
        compositions=(
            "data_story",
            "comparison_matrix",
            "process_flow",
            "editorial",
            "split_focus",
        ),
    ),
    StyleProfile(
        id="clean_business",
        theme="clean_business",
        keywords=(
            "商务",
            "汇报",
            "咨询",
            "战略",
            "经营",
            "企业",
            "管理层",
            "方案",
            "复盘",
        ),
        palette={
            "background": "#F7F9FC",
            "ink": "#10213A",
            "body": "#43546A",
            "muted": "#718096",
            "accent": "#2563EB",
            "secondary": "#60A5FA",
            "surface": "#E7EEF8",
        },
        display_font="Microsoft YaHei",
        body_font="Microsoft YaHei",
        art_direction="咨询式编辑设计；观点标题、证据结构和克制网格，依靠信息关系而不是装饰卡片",
        shape_language="精确网格、细分隔线、重点数字与少量色带",
        background_treatment="浅灰蓝纸面，章节页与数据页形成明暗节奏",
        image_treatment="理性裁切、统一冷调、配结论式图注",
        compositions=(
            "editorial",
            "data_story",
            "comparison_matrix",
            "split_focus",
            "process_flow",
        ),
    ),
)


def select_style_profile(
    prompt: str, hint: str = "", *, has_brand: bool = False
) -> StyleProfile:
    normalized = f"{prompt} {hint}".lower()
    scored: list[tuple[int, int, StyleProfile]] = []
    for index, profile in enumerate(STYLE_PROFILES):
        score = sum(4 for keyword in profile.keywords if keyword.lower() in normalized)
        if (
            hint
            and hint != "clean_business"
            and (profile.id == hint or profile.theme == hint)
        ):
            score += 8
        scored.append((score, -index, profile))
    best_score, _, best = max(scored, key=lambda item: (item[0], item[1]))
    if best_score > 0:
        return best
    # Brand-led decks default to the restrained business profile. Unbranded
    # creative briefs use the same profile until the user supplies a direction.
    return next(profile for profile in STYLE_PROFILES if profile.id == "clean_business")


def profile_by_theme(theme: str) -> StyleProfile:
    return next(
        (profile for profile in STYLE_PROFILES if profile.theme == theme),
        next(profile for profile in STYLE_PROFILES if profile.id == "clean_business"),
    )


# 面向用户的模板目录：把 10 套风格档案暴露成可 @ 引用的模板。
# 值为 (中文名, 一句话描述)；描述同时用于前端下拉和 @ 弹窗展示。
TEMPLATE_LABELS: dict[str, tuple[str, str]] = {
    "defense_corp": (
        "企业答辩蓝",
        "深海蓝科技封面配浅灰白企业卡片正文，高密度结构化排版，专为课程/毕业答辩与工程汇报打造",
    ),
    "neo_tech": (
        "新科技",
        "深空蓝紫、发光数据轨迹与几何网格，适合科技、AI、数字化主题",
    ),
    "editorial_luxury": (
        "杂志奢华",
        "象牙纸面、金色细线与超大衬线标题，适合高端品牌、时尚与艺术展",
    ),
    "playful_pop": (
        "活泼波普",
        "奶油底色配高饱和色块与贴纸标签，适合年轻、亲子、潮流内容",
    ),
    "organic_nature": (
        "自然有机",
        "米灰纸面、叶脉曲线与生态绿色系，适合环保、健康、可持续主题",
    ),
    "oriental_classic": (
        "东方古典",
        "宣纸暖底、朱砂点睛与长卷式留白，适合国风、传统文化、非遗",
    ),
    "academic_editorial": (
        "学术编辑",
        "冷白纸面、图注线与证据链分栏，适合学术、科研、医疗汇报",
    ),
    "soft_gradient": (
        "柔和渐变",
        "浅色雾面、紫粉渐变与舒展留白，适合生活方式、女性、治愈系内容",
    ),
    "dark_business": (
        "深色商务",
        "近黑蓝底、青绿高亮与暖色重点，适合沉稳决策与夜间路演",
    ),
    "clean_business": (
        "简约商务",
        "浅灰蓝纸面、精确网格与克制色带，适合汇报、咨询、复盘",
    ),
}


def template_catalog() -> list[dict]:
    """Return the built-in style profiles as user-facing template entries."""

    templates: list[dict] = []
    for profile in STYLE_PROFILES:
        label, description = TEMPLATE_LABELS.get(
            profile.id, (profile.id, profile.art_direction)
        )
        templates.append(
            {
                "id": profile.id,
                "name": label,
                "theme": profile.theme,
                "description": description,
                "keywords": list(profile.keywords),
                "palette": dict(profile.palette),
                "display_font": profile.display_font,
                "body_font": profile.body_font,
            }
        )
    return templates
