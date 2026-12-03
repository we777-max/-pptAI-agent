"""Gamma / MiniMax Agent style 1280x720 rich HTML/CSS/SVG slide renderer.

Generates self-contained, script-free HTML documents with layered gradients,
glassmorphism cards, contextual SVG icons, and inline SVG data visualizations
for every slide layout and all 9 built-in themes.
"""

from __future__ import annotations

import math
import re
from html import escape

_METRIC_RE = re.compile(
    r"(?:约|超|达|近)?\s*([+\-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(%|倍|x|X|万|亿|千|元|万元|亿元|天|小时|秒|ms|个|项|年|个月|家)"
)

# Crisp 24x24 Lucide-style stroke SVG icons (no external CDN needed).
_ICONS: dict[str, str] = {
    "spark": '<path d="M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2z"/>',
    "chart": '<path d="M3 3v18h18"/><path d="M7 14l4-4 4 3 5-6"/>',
    "shield": '<path d="M12 3l7 4v5c0 5-3.5 8-7 9-3.5-1-7-4-7-9V7l7-4z"/><path d="M9 12l2 2 4-4"/>',
    "layers": '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 12 12 17 22 12"/><polyline points="2 17 12 22 22 17"/>',
    "bolt": '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    "target": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.5"/>',
    "users": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    "check": '<circle cx="12" cy="12" r="9"/><path d="M8.5 12.5l2.5 2.5 4.5-5"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15.5 14"/>',
    "cpu": '<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
}


def _pick_icon(text: str, index: int) -> str:
    lower = text.lower()
    if any(k in lower for k in ("安全", "权限", "私有", "隔离", "合规", "风控")):
        key = "shield"
    elif any(k in lower for k in ("数据", "增长", "营收", "转化", "指标", "率", "%", "趋势")):
        key = "chart"
    elif any(k in lower for k in ("效率", "提速", "快", "自动", "毫秒", "秒")):
        key = "bolt"
    elif any(k in lower for k in ("客户", "用户", "团队", "协同", "组织", "受众")):
        key = "users"
    elif any(k in lower for k in ("架构", "模型", "智能体", "ai", "芯片", "技术", "系统")):
        key = "cpu"
    elif any(k in lower for k in ("阶段", "时间", "路线", "周期", "q1", "q2", "q3", "q4")):
        key = "clock"
    elif any(k in lower for k in ("目标", "落地", "行动", "战略", "核心")):
        key = "target"
    elif any(k in lower for k in ("知识", "文档", "模板", "沉淀", "层")):
        key = "layers"
    else:
        cycle = ("spark", "layers", "target", "bolt", "chart", "check")
        key = cycle[index % len(cycle)]
    return (
        '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        f"{_ICONS[key]}</svg>"
    )


def _is_dark(hex_color: str) -> bool:
    v = hex_color.lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    if len(v) != 6:
        return False
    r, g, b = int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
    return (0.299 * r + 0.587 * g + 0.114 * b) < 130


def _hex_rgba(hex_color: str, alpha: float) -> str:
    v = hex_color.lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    if len(v) != 6:
        return f"rgba(99,102,241,{alpha})"
    r, g, b = int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
    return f"rgba({r},{g},{b},{alpha:.2f})"


def _split_item(text: str) -> tuple[str, str]:
    clean = re.sub(r"^[•·\-\*]\s*", "", text).strip()
    for sep in ("：", ":", "——", "—"):
        if sep in clean:
            head, body = clean.split(sep, 1)
            head, body = head.strip(), body.strip()
            if 1 <= len(head) <= 20 and body:
                return head, body
    return "", clean


def _style_archetype(style_family: str) -> str:
    if style_family == "defense_corp":
        return "defense"
    if style_family in {"neo_tech", "dark_business"}:
        return "tech"
    if style_family == "oriental_classic":
        return "oriental"
    if style_family in {"editorial_luxury", "academic_editorial", "clean_business"}:
        return "editorial"
    return "playful"


def _base_css(
    palette: dict[str, str],
    display_font: str,
    body_font: str,
    style_family: str = "neo_tech",
) -> str:
    bg = palette["background"]
    ink = palette["ink"]
    body = palette["body"]
    muted = palette["muted"]
    accent = palette["accent"]
    secondary = palette["secondary"]
    surface = palette["surface"]
    dark = _is_dark(bg)
    archetype = _style_archetype(style_family)

    card_bg = _hex_rgba(surface, 0.72 if dark else 0.94)
    card_border = _hex_rgba(accent, 0.28 if dark else 0.22)
    subtle_grid = _hex_rgba(ink, 0.045 if dark else 0.03)
    glow_a = _hex_rgba(accent, 0.24 if dark else 0.10)
    glow_b = _hex_rgba(secondary, 0.20 if dark else 0.08)

    if archetype == "defense":
        slide_bg = bg
        card_bg = "#FFFFFF"
        card_border = "#D8E0F0"
        grid_display = "none"
        card_radius = "12px"
        card_shadow = "0 4px 16px rgba(11, 23, 54, 0.06)"
        card_top_h = "4px"
        top_bar_h = "6px"
    elif archetype == "editorial":
        slide_bg = f"linear-gradient(180deg, {bg} 0%, {_hex_rgba(surface, 0.45)} 100%)"
        grid_display = "none"
        card_radius = "8px"
        card_shadow = "0 4px 18px rgba(15, 23, 42, 0.06)"
        card_top_h = "3px"
        top_bar_h = "6px"
    elif archetype == "oriental":
        slide_bg = f"radial-gradient(circle at 90% 10%, {_hex_rgba(secondary, 0.10)} 0%, transparent 45%), linear-gradient(160deg, {bg} 0%, {_hex_rgba(surface, 0.72)} 100%)"
        grid_display = "none"
        card_radius = "4px"
        card_shadow = "0 6px 20px rgba(44, 36, 28, 0.07)"
        card_top_h = "2px"
        top_bar_h = "4px"
    elif archetype == "playful":
        slide_bg = (
            f"radial-gradient(circle at 88% 16%, {_hex_rgba(accent, 0.18)} 0%, transparent 42%),"
            f"radial-gradient(circle at 10% 86%, {_hex_rgba(secondary, 0.18)} 0%, transparent 42%),"
            f"{bg}"
        )
        grid_display = "none"
        card_radius = "24px"
        card_shadow = "0 14px 32px rgba(37, 33, 58, 0.09)"
        card_top_h = "4px"
        top_bar_h = "6px"
    else:  # tech
        slide_bg = (
            f"radial-gradient(circle at 86% 14%, {glow_a} 0%, transparent 46%),"
            f"radial-gradient(circle at 12% 88%, {glow_b} 0%, transparent 44%),"
            f"linear-gradient(135deg, {bg} 0%, {_hex_rgba(surface, 0.65)} 100%)"
        )
        grid_display = "block"
        card_radius = "18px"
        card_shadow = "0 18px 44px rgba(0, 0, 0, 0.36)"
        card_top_h = "3px"
        top_bar_h = "5px"

    oriental_frame = (
        f".slide::after {{ content: ''; position: absolute; inset: 18px; border: 1px solid {_hex_rgba(accent, 0.3)}; pointer-events: none; }}"
        if archetype == "oriental"
        else ""
    )

    return f"""
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 1280px; height: 720px; overflow: hidden;
      font-family: '{body_font}', 'PingFang SC', 'Microsoft YaHei', system-ui, -apple-system, sans-serif;
      background: {bg}; color: {ink};
      -webkit-font-smoothing: antialiased;
    }}
    .slide {{
      position: relative; width: 1280px; height: 720px; overflow: hidden;
      background: {slide_bg};
      padding: 46px 64px 44px;
      display: flex; flex-direction: column;
    }}
    {oriental_frame}
    .grid-mesh {{
      display: {grid_display};
      position: absolute; inset: 0; pointer-events: none;
      background-image:
        linear-gradient({subtle_grid} 1px, transparent 1px),
        linear-gradient(90deg, {subtle_grid} 1px, transparent 1px);
      background-size: 48px 48px;
      mask-image: radial-gradient(circle at 50% 45%, black 35%, transparent 92%);
    }}
    .top-bar {{
      position: absolute; top: 0; left: 0; right: 0; height: {top_bar_h};
      background: linear-gradient(90deg, {accent}, {secondary});
    }}
    .header {{
      position: relative; z-index: 2; margin-bottom: 22px;
      display: flex; flex-direction: column; gap: 8px;
      {f'padding-bottom: 14px; border-bottom: 1.5px solid {_hex_rgba(ink, 0.12)};' if archetype in {'editorial', 'oriental', 'defense'} else ''}
    }}
    .eyebrow-row {{
      display: flex; align-items: center; gap: 10px;
      font-size: 12px; font-weight: 700; letter-spacing: 0.12em;
      text-transform: uppercase; color: {accent};
      {'align-self: flex-start; padding: 4px 12px; border-radius: 999px; background: #EAF0FF;' if archetype == 'defense' else ''}
    }}
    .eyebrow-dot {{
      width: 8px; height: 8px; border-radius: {'2px' if archetype in {'editorial', 'oriental'} else '50%'};
      background: linear-gradient(135deg, {accent}, {secondary});
      {'box-shadow: 0 0 12px ' + accent + ';' if archetype == 'tech' else ''}
    }}
    .title {{
      font-family: '{display_font}', 'PingFang SC', 'Microsoft YaHei', sans-serif;
      font-size: 34px; font-weight: 800; line-height: 1.2; letter-spacing: -0.02em;
      color: {ink};
    }}
    .subtitle {{
      font-size: 16px; line-height: 1.45; color: {muted}; max-width: 980px;
    }}
    .content {{
      position: relative; z-index: 2; flex: 1; min-height: 0;
      display: flex; flex-direction: column; justify-content: center;
    }}
    .card {{
      background: {card_bg};
      border: 1px solid {card_border};
      border-radius: {card_radius};
      box-shadow: {card_shadow};
      {'backdrop-filter: blur(12px);' if archetype == 'tech' else ''}
      position: relative; overflow: hidden;
    }}
    .card::before {{
      content: ""; position: absolute; top: 0; left: 0; right: 0; height: {card_top_h};
      background: linear-gradient(90deg, {accent}, {secondary});
      opacity: 0.85;
    }}
    .icon-box {{
      width: 42px; height: 42px; border-radius: {'8px' if archetype in {'editorial', 'oriental'} else '12px'}; flex-shrink: 0;
      display: flex; align-items: center; justify-content: center;
      background: linear-gradient(135deg, {_hex_rgba(accent, 0.16)}, {_hex_rgba(secondary, 0.18)});
      border: 1px solid {_hex_rgba(accent, 0.32)};
      color: {accent};
    }}
    .footer {{
      position: relative; z-index: 2; margin-top: 16px;
      display: flex; justify-content: space-between; align-items: center;
      font-size: 12px; color: {muted};
    }}
    .page-pill {{
      padding: 3px 10px; border-radius: {'4px' if archetype in {'editorial', 'oriental'} else '999px'};
      background: {'#EAF0FF' if archetype == 'defense' else _hex_rgba(surface, 0.85)};
      border: 1px solid {'#C7D6FA' if archetype == 'defense' else _hex_rgba(muted, 0.25)};
      {'color: ' + accent + ';' if archetype == 'defense' else ''}
      font-weight: 700;
    }}
    """


def _render_cover_html(
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
    deck_title: str,
    style_family: str,
) -> str:
    accent = palette["accent"]
    secondary = palette["secondary"]
    ink = palette["ink"]
    body = palette["body"]
    muted = palette["muted"]
    surface = palette["surface"]
    dark = _is_dark(palette["background"])

    chips = bullets[:3] or ([subtitle] if subtitle else [])
    chip_html = "".join(
        f'<div class="cover-chip"><span class="chip-idx">0{i + 1}</span><span>{escape(c[:48])}</span></div>'
        for i, c in enumerate(chips[:3])
    )
    title_text = title or deck_title or "演示文稿"
    title_fs = 54 if len(title_text) <= 16 else 44 if len(title_text) <= 28 else 36

    if style_family == "defense_corp":
        cards = bullets[:4] or ([subtitle] if subtitle else ["多智能体协同", "系统架构设计", "工程落地验证", "总结与展望"])
        right_cards_html = ""
        for idx, raw in enumerate(cards[:4]):
            head, detail = _split_item(raw)
            if not head:
                head = f"核心要点 0{idx + 1}"
                detail = raw
            right_cards_html += (
                '<div class="def-item">'
                f'<div class="def-item-title">0{idx + 1} · {escape(head[:22])}</div>'
                f'<div class="def-item-desc">{escape(detail[:62])}</div>'
                "</div>"
            )
        def_css = f"""
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        html, body {{
          width: 1280px; height: 720px; overflow: hidden;
          font-family: '{body_font}', 'PingFang SC', 'Microsoft YaHei', sans-serif;
          background: #0B1736; color: #FFFFFF; -webkit-font-smoothing: antialiased;
        }}
        .def-cover {{
          position: relative; width: 1280px; height: 720px; overflow: hidden;
          background: linear-gradient(135deg, #0B1736 0%, #10214A 100%);
          padding: 58px 60px 54px 76px;
          display: grid; grid-template-columns: 1.32fr 0.68fr; gap: 40px; align-items: stretch;
        }}
        .def-left-bar {{
          position: absolute; top: 0; bottom: 0; left: 0; width: 15px;
          background: linear-gradient(180deg, {accent}, {secondary});
        }}
        .def-main {{
          display: flex; flex-direction: column; justify-content: center; gap: 22px;
        }}
        .def-badge {{
          align-self: flex-start; padding: 7px 16px; border-radius: 999px;
          background: #1C3570; border: 1px solid #2F529E;
          color: #93C5FD; font-size: 13px; font-weight: 700; letter-spacing: 0.08em;
        }}
        .def-title {{
          font-family: '{display_font}', 'PingFang SC', 'Microsoft YaHei', sans-serif;
          font-size: {min(title_fs, 48)}px; font-weight: 800; line-height: 1.22;
          color: #FFFFFF; letter-spacing: -0.02em;
        }}
        .def-rule {{
          width: 92px; height: 5px; border-radius: 99px;
          background: linear-gradient(90deg, {accent}, {secondary});
        }}
        .def-sub {{
          font-size: 19px; line-height: 1.58; color: #CBD5E1; max-width: 720px;
        }}
        .def-meta-box {{
          margin-top: 12px; padding: 18px 22px; border-radius: 12px;
          background: #112248; border: 1px solid #243E78;
          display: flex; flex-wrap: wrap; gap: 10px 26px;
          font-size: 13.5px; color: #E2E8F0;
        }}
        .def-meta-box strong {{ color: #93C5FD; font-weight: 700; }}
        .def-panel {{
          background: #162B5B; border: 1.5px solid #284584; border-radius: 16px;
          padding: 26px 24px; display: flex; flex-direction: column; gap: 14px;
        }}
        .def-panel-head {{
          font-size: 18px; font-weight: 800; color: #FFFFFF;
        }}
        .def-panel-rule {{
          width: 68px; height: 4px; border-radius: 99px; background: {secondary};
          margin-bottom: 4px;
        }}
        .def-items {{
          flex: 1; display: flex; flex-direction: column; justify-content: space-between; gap: 12px;
        }}
        .def-item {{
          flex: 1; padding: 14px 16px; border-radius: 11px;
          background: #1E366E; border: 1px solid rgba(125, 211, 252, 0.16);
          display: flex; flex-direction: column; justify-content: center; gap: 6px;
        }}
        .def-item-title {{
          font-size: 14.5px; font-weight: 700; color: #7DD3FC;
        }}
        .def-item-desc {{
          font-size: 13px; line-height: 1.42; color: #E2E8F0;
        }}
        """
        return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><style>{def_css}</style></head>
        <body><div class="def-cover"><div class="def-left-bar"></div>
          <div class="def-main">
            <div class="def-badge">ENTERPRISE DEFENSE · 工程答辩与项目汇报</div>
            <h1 class="def-title">{escape(title_text)}</h1>
            <div class="def-rule"></div>
            <p class="def-sub">{escape(subtitle or "结构化工程答辩与专业项目演示")}</p>
            <div class="def-meta-box">
              <span><strong>风格体系：</strong>企业答辩蓝</span>
              <span><strong>演示主题：</strong>{escape((deck_title or title_text)[:28])}</span>
            </div>
          </div>
          <div class="def-panel">
            <div class="def-panel-head">核心内容速览</div>
            <div class="def-panel-rule"></div>
            <div class="def-items">{right_cards_html}</div>
          </div>
        </div></body></html>"""
    extra_css = f"""
    .cover-wrap {{
      position: relative; z-index: 2; flex: 1;
      display: grid; grid-template-columns: 1.22fr 0.78fr; gap: 44px; align-items: center;
    }}
    .cover-tag {{
      display: inline-flex; align-items: center; gap: 8px;
      padding: 6px 14px; border-radius: 999px;
      background: {_hex_rgba(accent, 0.16)}; border: 1px solid {_hex_rgba(accent, 0.4)};
      color: {accent}; font-size: 13px; font-weight: 700; letter-spacing: 0.12em;
      text-transform: uppercase; margin-bottom: 24px;
    }}
    .cover-title {{
      font-family: '{display_font}', 'PingFang SC', 'Microsoft YaHei', sans-serif;
      font-size: {title_fs}px; font-weight: 800; line-height: 1.15;
      letter-spacing: -0.025em; color: {ink}; margin-bottom: 22px;
    }}
    .cover-rule {{
      width: 86px; height: 5px; border-radius: 99px; margin-bottom: 22px;
      background: linear-gradient(90deg, {accent}, {secondary});
    }}
    .cover-sub {{
      font-size: 20px; line-height: 1.55; color: {body}; max-width: 640px;
    }}
    .cover-visual {{
      position: relative; height: 520px; border-radius: 26px;
      background: linear-gradient(155deg, {_hex_rgba(surface, 0.85)}, {_hex_rgba(accent, 0.12)});
      border: 1px solid {_hex_rgba(accent, 0.3)};
      padding: 28px; display: flex; flex-direction: column; justify-content: space-between;
      box-shadow: 0 24px 60px rgba(0,0,0,{0.35 if dark else 0.12});
      overflow: hidden;
    }}
    .cover-svg {{ width: 100%; height: 240px; }}
    .cover-chips {{ display: flex; flex-direction: column; gap: 10px; position: relative; z-index: 2; }}
    .cover-chip {{
      display: flex; align-items: center; gap: 12px;
      padding: 11px 14px; border-radius: 12px;
      background: {_hex_rgba(palette["background"], 0.62 if dark else 0.82)};
      border: 1px solid {_hex_rgba(accent, 0.22)};
      font-size: 13.5px; color: {body}; line-height: 1.35;
    }}
    .chip-idx {{
      font-weight: 800; font-size: 12px; color: {accent};
      padding: 3px 8px; border-radius: 8px;
      background: {_hex_rgba(accent, 0.16)}; flex-shrink: 0;
    }}
    """
    svg_art = f"""
    <svg class="cover-svg" viewBox="0 0 380 230" fill="none">
      <defs>
        <linearGradient id="g1" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="{accent}"/>
          <stop offset="100%" stop-color="{secondary}"/>
        </linearGradient>
        <linearGradient id="g2" x1="0" y1="1" x2="1" y2="0">
          <stop offset="0%" stop-color="{accent}" stop-opacity="0.32"/>
          <stop offset="100%" stop-color="{secondary}" stop-opacity="0.04"/>
        </linearGradient>
      </defs>
      <circle cx="265" cy="95" r="82" fill="url(#g2)"/>
      <circle cx="265" cy="95" r="54" stroke="url(#g1)" stroke-width="2" stroke-dasharray="6 6"/>
      <circle cx="265" cy="95" r="24" fill="url(#g1)" opacity="0.88"/>
      <path d="M24 180 C90 155, 130 92, 195 112 C250 130, 290 60, 355 44" stroke="url(#g1)" stroke-width="3.5" stroke-linecap="round"/>
      <path d="M24 180 C90 155, 130 92, 195 112 C250 130, 290 60, 355 44 L355 215 L24 215 Z" fill="url(#g2)"/>
      <circle cx="195" cy="112" r="6" fill="{accent}"/>
      <circle cx="355" cy="44" r="7" fill="{secondary}"/>
      <rect x="24" y="24" width="110" height="12" rx="6" fill="{_hex_rgba(accent, 0.35)}"/>
      <rect x="24" y="46" width="72" height="8" rx="4" fill="{_hex_rgba(muted, 0.35)}"/>
    </svg>
    """
    return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><style>
    {_base_css(palette, display_font, body_font, style_family)}{extra_css}
    </style></head><body><div class="slide"><div class="grid-mesh"></div><div class="top-bar"></div>
    <div class="cover-wrap">
      <div>
        <div class="cover-tag"><span class="eyebrow-dot"></span>{escape(style_family.replace("_", " ").upper())}</div>
        <h1 class="cover-title">{escape(title_text)}</h1>
        <div class="cover-rule"></div>
        <p class="cover-sub">{escape(subtitle or "结构化 AI 演示文稿")}</p>
      </div>
      <div class="cover-visual">
        {svg_art}
        <div class="cover-chips">{chip_html}</div>
      </div>
    </div>
    </div></body></html>"""


def _render_section_html(
    index: int,
    title: str,
    subtitle: str,
    palette: dict[str, str],
    display_font: str,
    body_font: str,
    total: int,
    style_family: str = "neo_tech",
) -> str:
    accent = palette["accent"]
    secondary = palette["secondary"]
    extra_css = f"""
    .sec-card {{
      position: relative; z-index: 2; margin: auto; width: 100%;
      padding: 64px 72px; border-radius: 26px;
      display: flex; flex-direction: column; gap: 18px;
    }}
    .sec-watermark {{
      position: absolute; right: 56px; top: 18px;
      font-size: 168px; font-weight: 900; line-height: 1;
      color: {_hex_rgba(accent, 0.12)}; letter-spacing: -0.04em;
    }}
    .sec-num {{
      font-size: 20px; font-weight: 800; letter-spacing: 0.16em;
      color: {accent}; text-transform: uppercase;
    }}
    .sec-title {{
      font-family: '{display_font}', 'PingFang SC', 'Microsoft YaHei', sans-serif;
      font-size: 46px; font-weight: 800; line-height: 1.18; max-width: 820px;
    }}
    .sec-line {{
      width: 96px; height: 5px; border-radius: 99px;
      background: linear-gradient(90deg, {accent}, {secondary});
    }}
    .sec-sub {{ font-size: 20px; line-height: 1.5; color: {palette["body"]}; max-width: 780px; }}
    """
    return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><style>
    {_base_css(palette, display_font, body_font, style_family)}{extra_css}
    </style></head><body><div class="slide"><div class="grid-mesh"></div><div class="top-bar"></div>
    <div class="card sec-card">
      <div class="sec-watermark">{index + 1:02d}</div>
      <div class="sec-num">SECTION {index + 1:02d}</div>
      <h1 class="sec-title">{escape(title or f"章节 {index + 1}")}</h1>
      <div class="sec-line"></div>
      <p class="sec-sub">{escape(subtitle)}</p>
    </div>
    <div class="footer"><span>SECTION OVERVIEW</span><span class="page-pill">{index + 1} / {total}</span></div>
    </div></body></html>"""


def _render_stat_html(
    index: int,
    total: int,
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
    style_family: str = "neo_tech",
) -> str:
    accent = palette["accent"]
    secondary = palette["secondary"]
    items = bullets[:6] or [subtitle or "核心数据指标"]
    kpi_items = items[:4]
    rest_items = items[4:]

    parsed_metrics: list[tuple[str, float, str, str]] = []
    for idx, text in enumerate(kpi_items):
        m = _METRIC_RE.search(text)
        if m:
            num_str = m.group(1)
            unit = m.group(2)
            try:
                num_val = abs(float(num_str.replace(",", "")))
            except ValueError:
                num_val = float(idx + 1) * 25
            display_val = f"{num_str}{unit}"
        else:
            display_val = f"0{idx + 1}"
            num_val = float(75 - idx * 12)
        head, body = _split_item(text)
        parsed_metrics.append((display_val, num_val, head or body[:16], body))

    max_val = max((m[1] for m in parsed_metrics), default=100.0) or 100.0
    cols = len(parsed_metrics)
    kpi_cards = []
    for idx, (val, num, head, body) in enumerate(parsed_metrics):
        pct = max(24, min(100, int((num / max_val) * 100)))
        bar_c = accent if idx % 2 == 0 else secondary
        kpi_cards.append(
            f"""
            <div class="card kpi-card">
              <div class="kpi-top">
                <span class="icon-box">{_pick_icon(head + body, idx)}</span>
                <span class="kpi-tag">KPI 0{idx + 1}</span>
              </div>
              <div class="kpi-val" style="color:{bar_c}">{escape(val)}</div>
              <div class="kpi-head">{escape(head)}</div>
              <div class="kpi-desc">{escape(body if body != head else "")}</div>
              <div class="kpi-bar-track"><div class="kpi-bar-fill" style="width:{pct}%;background:linear-gradient(90deg,{bar_c},{secondary if bar_c == accent else accent})"></div></div>
            </div>
            """
        )

    # Mini inline SVG bar chart if we have space at bottom
    chart_bars = []
    for idx, (val, num, head, _) in enumerate(parsed_metrics):
        pct = max(22, min(100, int((num / max_val) * 100)))
        bar_c = accent if idx % 2 == 0 else secondary
        chart_bars.append(
            f'<div class="mini-bar-row"><span class="mini-lbl">{escape(head[:14])}</span>'
            f'<div class="mini-track"><div class="mini-fill" style="width:{pct}%;background:{bar_c}"></div></div>'
            f'<span class="mini-val">{escape(val)}</span></div>'
        )
    rest_html = ""
    if rest_items:
        rest_html = "".join(f"<li>{escape(r)}</li>" for r in rest_items)
        bottom_block = f'<div class="card bottom-strip"><ul>{rest_html}</ul></div>'
    else:
        bottom_block = f'<div class="card bottom-strip chart-strip"><div class="chart-title">关键指标对比可视化</div><div class="mini-bars">{"".join(chart_bars)}</div></div>'

    extra_css = f"""
    .kpi-grid {{
      display: grid; grid-template-columns: repeat({cols}, 1fr); gap: 20px; margin-bottom: 18px;
    }}
    .kpi-card {{
      padding: 22px 22px 18px; display: flex; flex-direction: column; gap: 10px;
    }}
    .kpi-top {{ display: flex; justify-content: space-between; align-items: center; }}
    .kpi-tag {{
      font-size: 11px; font-weight: 700; letter-spacing: 0.1em; color: {palette["muted"]};
    }}
    .kpi-val {{
      font-family: '{display_font}', sans-serif;
      font-size: {40 if cols <= 3 else 34}px; font-weight: 900; line-height: 1.05; letter-spacing: -0.02em;
    }}
    .kpi-head {{ font-size: 15px; font-weight: 700; color: {palette["ink"]}; line-height: 1.3; }}
    .kpi-desc {{ font-size: 13px; color: {palette["body"]}; line-height: 1.42; flex: 1; }}
    .kpi-bar-track {{
      height: 6px; border-radius: 99px; background: {_hex_rgba(palette["muted"], 0.2)}; overflow: hidden; margin-top: 4px;
    }}
    .kpi-bar-fill {{ height: 100%; border-radius: 99px; }}
    .bottom-strip {{ padding: 18px 24px; }}
    .bottom-strip ul {{ list-style: none; display: flex; flex-direction: column; gap: 8px; font-size: 14px; color: {palette["body"]}; }}
    .chart-title {{ font-size: 13px; font-weight: 700; color: {palette["muted"]}; margin-bottom: 12px; letter-spacing: 0.06em; }}
    .mini-bars {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px 32px; }}
    .mini-bar-row {{ display: grid; grid-template-columns: 130px 1fr 76px; gap: 12px; align-items: center; font-size: 13px; }}
    .mini-lbl {{ color: {palette["body"]}; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .mini-track {{ height: 8px; border-radius: 99px; background: {_hex_rgba(palette["muted"], 0.2)}; overflow: hidden; }}
    .mini-fill {{ height: 100%; border-radius: 99px; }}
    .mini-val {{ text-align: right; font-weight: 700; color: {palette["ink"]}; }}
    """
    return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><style>
    {_base_css(palette, display_font, body_font, style_family)}{extra_css}
    </style></head><body><div class="slide"><div class="grid-mesh"></div><div class="top-bar"></div>
    <div class="header">
      <div class="eyebrow-row"><span class="eyebrow-dot"></span>DATA & METRICS</div>
      <h1 class="title">{escape(title)}</h1>
      {f'<p class="subtitle">{escape(subtitle)}</p>' if subtitle else ''}
    </div>
    <div class="content">
      <div class="kpi-grid">{"".join(kpi_cards)}</div>
      {bottom_block}
    </div>
    <div class="footer"><span>DATA STORY</span><span class="page-pill">{index + 1} / {total}</span></div>
    </div></body></html>"""


def _render_two_column_html(
    index: int,
    total: int,
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
    style_family: str = "neo_tech",
) -> str:
    accent = palette["accent"]
    secondary = palette["secondary"]
    items = bullets[:6] or [subtitle or "对比要点"]
    mid = max(1, math.ceil(len(items) / 2))
    left_items, right_items = items[:mid], items[mid:]

    def render_list(col_items: list[str], color: str, start_idx: int) -> str:
        rows = []
        for i, item in enumerate(col_items):
            head, body = _split_item(item)
            rows.append(
                f"""
                <div class="col-item">
                  <span class="icon-box" style="color:{color};border-color:{_hex_rgba(color, 0.35)}">{_pick_icon(item, start_idx + i)}</span>
                  <div>
                    {f'<div class="item-h">{escape(head)}</div>' if head else ''}
                    <div class="item-b">{escape(body)}</div>
                  </div>
                </div>
                """
            )
        return "".join(rows)

    total_chars = sum(len(x) for x in items)
    col_body_fs = 13 if total_chars > 260 else 13.5 if total_chars > 180 else 14.5
    extra_css = f"""
    .two-col {{
      display: grid; grid-template-columns: 1fr 1fr; gap: 24px; height: 100%; align-items: stretch;
    }}
    .col-card {{
      padding: 22px 24px; display: flex; flex-direction: column; gap: 14px;
    }}
    .col-card.right::before {{ background: linear-gradient(90deg, {secondary}, {accent}); }}
    .col-badge {{
      display: inline-flex; align-items: center; gap: 8px; align-self: flex-start;
      padding: 5px 12px; border-radius: 999px; font-size: 12px; font-weight: 700;
      letter-spacing: 0.08em;
    }}
    .col-list {{ display: flex; flex-direction: column; gap: 13px; flex: 1; justify-content: center; }}
    .col-item {{ display: flex; gap: 12px; align-items: flex-start; }}
    .item-h {{ font-size: 15.5px; font-weight: 700; color: {palette["ink"]}; margin-bottom: 3px; }}
    .item-b {{ font-size: {col_body_fs}px; line-height: 1.48; color: {palette["body"]}; }}
    """
    return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><style>
    {_base_css(palette, display_font, body_font, style_family)}{extra_css}
    </style></head><body><div class="slide"><div class="grid-mesh"></div><div class="top-bar"></div>
    <div class="header">
      <div class="eyebrow-row"><span class="eyebrow-dot"></span>COMPARISON & ANALYSIS</div>
      <h1 class="title">{escape(title)}</h1>
      {f'<p class="subtitle">{escape(subtitle)}</p>' if subtitle else ''}
    </div>
    <div class="content">
      <div class="two-col">
        <div class="card col-card left">
          <div class="col-badge" style="background:{_hex_rgba(accent, 0.16)};color:{accent}">DIMENSION 01</div>
          <div class="col-list">{render_list(left_items, accent, 0)}</div>
        </div>
        <div class="card col-card right">
          <div class="col-badge" style="background:{_hex_rgba(secondary, 0.16)};color:{secondary}">DIMENSION 02</div>
          <div class="col-list">{render_list(right_items or left_items, secondary, mid)}</div>
        </div>
      </div>
    </div>
    <div class="footer"><span>STRUCTURED COMPARISON</span><span class="page-pill">{index + 1} / {total}</span></div>
    </div></body></html>"""


def _render_timeline_html(
    index: int,
    total: int,
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
    style_family: str = "neo_tech",
) -> str:
    accent = palette["accent"]
    secondary = palette["secondary"]
    items = bullets[:5] or [subtitle or "阶段规划"]
    count = len(items)
    steps_html = []
    for idx, item in enumerate(items):
        head, body = _split_item(item)
        c = accent if idx % 2 == 0 else secondary
        steps_html.append(
            f"""
            <div class="tl-step">
              <div class="tl-node" style="background:linear-gradient(135deg,{c},{secondary if c == accent else accent});box-shadow:0 0 22px {_hex_rgba(c, 0.45)}">0{idx + 1}</div>
              <div class="card tl-card">
                <div class="tl-icon">{_pick_icon(item, idx)}</div>
                <div class="tl-h">{escape(head or f"阶段 {idx + 1}")}</div>
                <div class="tl-b">{escape(body)}</div>
              </div>
            </div>
            """
        )
    extra_css = f"""
    .tl-wrap {{ position: relative; padding-top: 12px; }}
    .tl-line {{
      position: absolute; top: 40px; left: 72px; right: 72px; height: 4px; border-radius: 99px;
      background: linear-gradient(90deg, {accent}, {secondary}); opacity: 0.65;
    }}
    .tl-grid {{
      position: relative; z-index: 2;
      display: grid; grid-template-columns: repeat({count}, 1fr); gap: 18px;
    }}
    .tl-step {{ display: flex; flex-direction: column; align-items: center; gap: 20px; }}
    .tl-node {{
      width: 56px; height: 56px; border-radius: 50%;
      display: flex; align-items: center; justify-content: center;
      font-size: 18px; font-weight: 800; color: #FFFFFF;
      border: 3px solid {palette["background"]};
    }}
    .tl-card {{
      width: 100%; min-height: 310px; padding: 22px 18px;
      display: flex; flex-direction: column; gap: 12px;
    }}
    .tl-icon {{ color: {accent}; }}
    .tl-h {{ font-size: 17px; font-weight: 700; color: {palette["ink"]}; line-height: 1.3; }}
    .tl-b {{ font-size: 14px; line-height: 1.55; color: {palette["body"]}; }}
    """
    return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><style>
    {_base_css(palette, display_font, body_font, style_family)}{extra_css}
    </style></head><body><div class="slide"><div class="grid-mesh"></div><div class="top-bar"></div>
    <div class="header">
      <div class="eyebrow-row"><span class="eyebrow-dot"></span>ROADMAP & PROCESS</div>
      <h1 class="title">{escape(title)}</h1>
      {f'<p class="subtitle">{escape(subtitle)}</p>' if subtitle else ''}
    </div>
    <div class="content">
      <div class="tl-wrap">
        <div class="tl-line"></div>
        <div class="tl-grid">{"".join(steps_html)}</div>
      </div>
    </div>
    <div class="footer"><span>EXECUTION ROADMAP</span><span class="page-pill">{index + 1} / {total}</span></div>
    </div></body></html>"""


def _render_quote_html(
    index: int,
    total: int,
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
    style_family: str = "neo_tech",
) -> str:
    accent = palette["accent"]
    main_q = bullets[0] if bullets else (subtitle or title)
    subs = bullets[1:4]
    sub_html = "".join(
        f'<div class="card q-pill"><span class="icon-box">{_pick_icon(s, i)}</span><span>{escape(s)}</span></div>'
        for i, s in enumerate(subs)
    )
    extra_css = f"""
    .q-hero {{
      padding: 40px 48px; margin-bottom: 22px; display: flex; flex-direction: column; gap: 14px;
    }}
    .q-mark {{
      font-size: 72px; line-height: 0.7; font-weight: 900; color: {accent}; opacity: 0.85;
    }}
    .q-text {{
      font-family: '{display_font}', sans-serif;
      font-size: 30px; font-weight: 700; line-height: 1.4; color: {palette["ink"]};
    }}
    .q-pills {{ display: grid; grid-template-columns: repeat({max(1, len(subs))}, 1fr); gap: 16px; }}
    .q-pill {{
      padding: 16px 18px; display: flex; gap: 12px; align-items: center;
      font-size: 14px; line-height: 1.45; color: {palette["body"]};
    }}
    """
    return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><style>
    {_base_css(palette, display_font, body_font, style_family)}{extra_css}
    </style></head><body><div class="slide"><div class="grid-mesh"></div><div class="top-bar"></div>
    <div class="header">
      <div class="eyebrow-row"><span class="eyebrow-dot"></span>KEY INSIGHT</div>
      <h1 class="title">{escape(title)}</h1>
    </div>
    <div class="content">
      <div class="card q-hero">
        <div class="q-mark">“</div>
        <div class="q-text">{escape(main_q)}</div>
      </div>
      {f'<div class="q-pills">{sub_html}</div>' if subs else ''}
    </div>
    <div class="footer"><span>CORE STATEMENT</span><span class="page-pill">{index + 1} / {total}</span></div>
    </div></body></html>"""


def _render_card_grid_html(
    index: int,
    total: int,
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
    style_family: str = "neo_tech",
) -> str:
    accent = palette["accent"]
    secondary = palette["secondary"]
    items = bullets[:6] or [subtitle or "核心要点"]
    count = len(items)
    cols = count if count <= 3 else (2 if count == 4 else 3)
    cards = []
    for idx, item in enumerate(items):
        head, body = _split_item(item)
        c = accent if idx % 2 == 0 else secondary
        cards.append(
            f"""
            <div class="card g-card">
              <div class="g-top">
                <span class="icon-box" style="color:{c};border-color:{_hex_rgba(c, 0.38)}">{_pick_icon(item, idx)}</span>
                <span class="g-num">0{idx + 1}</span>
              </div>
              {f'<div class="g-h">{escape(head)}</div>' if head else ''}
              <div class="g-b">{escape(body)}</div>
            </div>
            """
        )
    total_chars = sum(len(x) for x in items)
    body_fs = 13 if total_chars > 260 else 13.5 if total_chars > 180 else 14.5
    head_fs = 16 if total_chars > 260 else 17.5
    card_pad = "18px 20px 16px" if count > 3 else "24px 24px 22px"
    extra_css = f"""
    .g-grid {{
      display: grid; grid-template-columns: repeat({cols}, 1fr);
      gap: {16 if count > 3 else 20}px; align-items: stretch;
    }}
    .g-card {{
      padding: {card_pad}; display: flex; flex-direction: column; gap: {8 if count > 3 else 12}px;
      min-height: {205 if count > 3 else 340}px;
    }}
    .g-top {{ display: flex; justify-content: space-between; align-items: center; }}
    .g-num {{
      font-size: 20px; font-weight: 800; color: {_hex_rgba(palette["ink"], 0.16)};
    }}
    .g-h {{ font-size: {head_fs}px; font-weight: 700; color: {palette["ink"]}; line-height: 1.28; }}
    .g-b {{ font-size: {body_fs}px; line-height: 1.5; color: {palette["body"]}; }}
    """
    return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><style>
    {_base_css(palette, display_font, body_font, style_family)}{extra_css}
    </style></head><body><div class="slide"><div class="grid-mesh"></div><div class="top-bar"></div>
    <div class="header">
      <div class="eyebrow-row"><span class="eyebrow-dot"></span>KEY POINTS</div>
      <h1 class="title">{escape(title)}</h1>
      {f'<p class="subtitle">{escape(subtitle)}</p>' if subtitle else ''}
    </div>
    <div class="content">
      <div class="g-grid">{"".join(cards)}</div>
    </div>
    <div class="footer"><span>DECKLY RICH CANVAS</span><span class="page-pill">{index + 1} / {total}</span></div>
    </div></body></html>"""


def render_rich_slide_html(
    *,
    index: int,
    total: int,
    template: str,
    composition: str,
    style_family: str,
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
    deck_title: str,
) -> str:
    """Build a self-contained 1280x720 Gamma-style HTML/CSS/SVG slide."""
    if template == "cover" or index == 0:
        return _render_cover_html(
            title, subtitle, bullets, palette, display_font, body_font, deck_title, style_family
        )
    if template == "section":
        return _render_section_html(
            index, title, subtitle, palette, display_font, body_font, total, style_family
        )
    if template == "stat" or composition == "data_story":
        return _render_stat_html(
            index, total, title, subtitle, bullets, palette, display_font, body_font, style_family
        )
    if template == "two_column" or composition in {"comparison_matrix", "split_focus"}:
        return _render_two_column_html(
            index, total, title, subtitle, bullets, palette, display_font, body_font, style_family
        )
    if template == "timeline" or composition == "process_flow":
        return _render_timeline_html(
            index, total, title, subtitle, bullets, palette, display_font, body_font, style_family
        )
    if template == "quote" or composition == "quote_focus":
        return _render_quote_html(
            index, total, title, subtitle, bullets, palette, display_font, body_font, style_family
        )
    return _render_card_grid_html(
        index, total, title, subtitle, bullets, palette, display_font, body_font, style_family
    )
