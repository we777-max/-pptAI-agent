from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt


OUT = Path(__file__).resolve().parents[1] / "data" / "pptagent" / "comparison"
OUTPUT = OUT / "A_codex_ai_chip_launch.pptx"

W = 13.333
H = 7.5

NAVY = "06131F"
NAVY_2 = "0A1E2D"
PANEL = "102A3B"
CYAN = "43E6FF"
BLUE = "4B7BFF"
LIME = "B7FF65"
WHITE = "F5FAFF"
MUTED = "93A9BB"
GRID = "18394B"


def rgb(value: str) -> RGBColor:
    return RGBColor.from_string(value)


def rect(slide, x, y, w, h, fill, *, radius=False, line=None, transparency=0):
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE,
        Inches(x),
        Inches(y),
        Inches(w),
        Inches(h),
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(fill)
    shape.fill.transparency = transparency
    shape.line.color.rgb = rgb(line or fill)
    return shape


def ellipse(slide, x, y, w, h, fill, *, line=None, transparency=0):
    shape = slide.shapes.add_shape(
        MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(w), Inches(h)
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(fill)
    shape.fill.transparency = transparency
    shape.line.color.rgb = rgb(line or fill)
    return shape


def line(slide, x1, y1, x2, y2, color=GRID, width=1.2, dash=None):
    shape = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT,
        Inches(x1),
        Inches(y1),
        Inches(x2),
        Inches(y2),
    )
    shape.line.color.rgb = rgb(color)
    shape.line.width = Pt(width)
    if dash is not None:
        shape.line.dash_style = dash
    return shape


def text(
    slide,
    value,
    x,
    y,
    w,
    h,
    *,
    size=18,
    color=WHITE,
    bold=False,
    font="Microsoft YaHei",
    align=PP_ALIGN.LEFT,
    valign=MSO_ANCHOR.TOP,
    margin=0.02,
):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    frame = box.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.margin_left = Inches(margin)
    frame.margin_right = Inches(margin)
    frame.margin_top = Inches(margin)
    frame.margin_bottom = Inches(margin)
    frame.vertical_anchor = valign
    paragraph = frame.paragraphs[0]
    paragraph.text = value
    paragraph.alignment = align
    paragraph.font.name = font
    paragraph.font.size = Pt(size)
    paragraph.font.bold = bold
    paragraph.font.color.rgb = rgb(color)
    paragraph.space_after = Pt(0)
    return box


def base_slide(prs: Presentation, number: int, section: str):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    rect(slide, 0, 0, W, H, NAVY)
    for x in (0.65, 2.65, 4.65, 6.65, 8.65, 10.65, 12.65):
        line(slide, x, 0, x, H, GRID, 0.35)
    for y in (0.75, 2.25, 3.75, 5.25, 6.75):
        line(slide, 0, y, W, y, GRID, 0.35)
    text(slide, f"EDGE AI / {section.upper()}", 0.65, 0.28, 4.0, 0.25, size=8, color=CYAN, bold=True)
    text(slide, f"0{number}", 12.1, 0.25, 0.55, 0.28, size=8, color=MUTED, align=PP_ALIGN.RIGHT)
    return slide


def slide_title(slide, eyebrow: str, title_value: str, subtitle: str):
    text(slide, eyebrow.upper(), 0.7, 0.72, 4.5, 0.3, size=9, color=CYAN, bold=True)
    text(slide, title_value, 0.68, 1.05, 11.8, 0.72, size=27, bold=True)
    text(slide, subtitle, 0.7, 1.82, 10.9, 0.42, size=11, color=MUTED)


def add_chip(slide, x, y, size=2.25):
    rect(slide, x, y, size, size, PANEL, radius=True, line=CYAN)
    rect(slide, x + 0.27, y + 0.27, size - 0.54, size - 0.54, NAVY_2, radius=True, line=BLUE)
    for offset in (0.28, 0.68, 1.08, 1.48, 1.88):
        line(slide, x - 0.15, y + offset, x, y + offset, CYAN, 1.1)
        line(slide, x + size, y + offset, x + size + 0.15, y + offset, CYAN, 1.1)
        line(slide, x + offset, y - 0.15, x + offset, y, CYAN, 1.1)
        line(slide, x + offset, y + size, x + offset, y + size + 0.15, CYAN, 1.1)
    text(slide, "NPU", x + 0.35, y + 0.64, size - 0.7, 0.55, size=23, color=CYAN, bold=True, font="Bahnschrift", align=PP_ALIGN.CENTER)
    text(slide, "ON-DEVICE", x + 0.35, y + 1.25, size - 0.7, 0.3, size=8, color=MUTED, bold=True, align=PP_ALIGN.CENTER)


def add_pill(slide, label, x, y, w, color=CYAN):
    rect(slide, x, y, w, 0.34, NAVY_2, radius=True, line=color)
    text(slide, label, x + 0.08, y + 0.07, w - 0.16, 0.18, size=8, color=color, bold=True, align=PP_ALIGN.CENTER)


def build() -> Path:
    prs = Presentation()
    prs.slide_width = Inches(W)
    prs.slide_height = Inches(H)

    # 01 — cinematic cover
    slide = base_slide(prs, 1, "Launch")
    text(slide, "端侧智能", 0.7, 1.25, 7.5, 0.8, size=38, bold=True)
    text(slide, "进入实时响应时代", 0.7, 2.05, 7.5, 0.8, size=38, color=CYAN, bold=True)
    text(slide, "从云端依赖走向本地协同，让 AI 在设备上即时理解、决策与执行。", 0.72, 3.0, 6.25, 0.72, size=15, color=MUTED)
    add_pill(slide, "低延迟", 0.72, 4.0, 1.2)
    add_pill(slide, "强隐私", 2.05, 4.0, 1.2, BLUE)
    add_pill(slide, "稳体验", 3.38, 4.0, 1.2, LIME)
    add_chip(slide, 9.1, 2.05, 2.55)
    ellipse(slide, 8.45, 1.4, 3.85, 3.85, BLUE, transparency=88)
    ellipse(slide, 8.85, 1.8, 3.05, 3.05, CYAN, transparency=92)
    text(slide, "PRODUCT LAUNCH / 2026", 0.72, 6.62, 3.0, 0.25, size=8, color=MUTED)

    # 02 — problem / experience chain
    slide = base_slide(prs, 2, "Opportunity")
    slide_title(slide, "01 / Why now", "体验瓶颈正在从算力转向响应链路", "用户感知的不是参数，而是等待、断网和数据边界。")
    stages = [
        ("感知", "数据采集", "输入常被网络与权限打断"),
        ("理解", "模型推理", "云端往返放大交互延迟"),
        ("行动", "结果执行", "弱网让关键功能不可用"),
    ]
    for index, (tag, title_value, body) in enumerate(stages):
        x = 0.75 + index * 3.05
        rect(slide, x, 2.75, 2.65, 2.45, PANEL, radius=True, line=GRID)
        text(slide, f"0{index + 1}", x + 0.22, 2.98, 0.5, 0.32, size=10, color=CYAN, bold=True)
        text(slide, tag, x + 0.75, 3.0, 1.35, 0.28, size=9, color=MUTED)
        text(slide, title_value, x + 0.22, 3.55, 2.15, 0.42, size=17, bold=True)
        text(slide, body, x + 0.22, 4.2, 2.12, 0.63, size=10, color=MUTED)
        if index < 2:
            line(slide, x + 2.66, 3.95, x + 3.0, 3.95, CYAN, 1.8)
    rect(slide, 10.15, 2.75, 2.4, 2.45, CYAN, radius=True, line=CYAN)
    text(slide, "端侧机会", 10.4, 3.04, 1.85, 0.35, size=10, color=NAVY, bold=True)
    text(slide, "把关键链路\n缩短到设备内", 10.4, 3.55, 1.85, 0.92, size=21, color=NAVY, bold=True)
    text(slide, "更快 · 更稳 · 更可控", 10.4, 4.65, 1.85, 0.25, size=8, color=NAVY, bold=True)
    text(slide, "设计判断", 0.75, 5.72, 1.0, 0.24, size=8, color=CYAN, bold=True)
    text(slide, "先解决高频、强交互、对时延敏感的任务，再逐步扩大模型边界。", 1.75, 5.64, 9.7, 0.42, size=13, bold=True)

    # 03 — architecture map
    slide = base_slide(prs, 3, "Architecture")
    slide_title(slide, "02 / System", "三条技术路径共同兑现端侧价值", "算力、能效和工具链必须同步优化，单点参数领先并不足够。")
    add_chip(slide, 5.53, 2.78, 2.25)
    nodes = [
        (0.9, 2.62, "异构计算", "CPU / GPU / NPU\n按负载协同"),
        (0.9, 4.62, "内存调度", "减少数据搬运\n释放持续性能"),
        (9.86, 2.62, "编译工具链", "模型快速适配\n降低部署门槛"),
        (9.86, 4.62, "安全与隐私", "敏感数据本地留存\n建立可信边界"),
    ]
    for x, y, title_value, body in nodes:
        rect(slide, x, y, 2.55, 1.35, PANEL, radius=True, line=GRID)
        text(slide, title_value, x + 0.22, y + 0.22, 2.1, 0.3, size=13, bold=True)
        text(slide, body, x + 0.22, y + 0.66, 2.1, 0.52, size=9, color=MUTED)
    for x1, y1, x2, y2 in (
        (3.45, 3.25, 5.53, 3.65),
        (3.45, 5.25, 5.53, 4.15),
        (7.78, 3.65, 9.86, 3.25),
        (7.78, 4.15, 9.86, 5.25),
    ):
        line(slide, x1, y1, x2, y2, CYAN, 1.6)
    text(slide, "统一目标：把模型能力转化为稳定、可量产的设备体验", 3.62, 6.15, 6.2, 0.35, size=11, color=LIME, bold=True, align=PP_ALIGN.CENTER)

    # 04 — use cases
    slide = base_slide(prs, 4, "Use cases")
    slide_title(slide, "03 / Scenarios", "四类场景最先形成可感知收益", "优先选择高频、即时反馈、对网络依赖敏感的真实任务。")
    cards = [
        (0.75, 2.6, 3.1, 1.45, "01", "会议协同", "实时摘要 · 翻译 · 待办提取", CYAN),
        (4.05, 2.6, 4.2, 1.45, "02", "影像增强", "离线修复 · 智能剪辑 · 即时预览", BLUE),
        (8.45, 2.6, 4.1, 1.45, "03", "本地助手", "个人知识检索 · 隐私问答 · 自动执行", LIME),
        (0.75, 4.3, 5.0, 1.5, "04", "工业识别", "异常检测与现场处置，不依赖稳定外网", BLUE),
        (5.95, 4.3, 6.6, 1.5, "KEY", "选择原则", "可感知收益 × 部署可行性 × 规模复制潜力", CYAN),
    ]
    for x, y, w, h, index, title_value, body, accent in cards:
        rect(slide, x, y, w, h, PANEL, radius=True, line=accent)
        text(slide, index, x + 0.2, y + 0.18, 0.55, 0.28, size=9, color=accent, bold=True)
        text(slide, title_value, x + 0.82, y + 0.16, w - 1.02, 0.35, size=15, bold=True)
        text(slide, body, x + 0.2, y + 0.82, w - 0.4, 0.3, size=9, color=MUTED)
    text(slide, "不是“什么都能跑”，而是“关键任务值得在端侧跑”。", 0.76, 6.25, 11.4, 0.38, size=17, bold=True)

    # 05 — evaluation framework
    slide = base_slide(prs, 5, "Validation")
    slide_title(slide, "04 / Proof", "验证体系不只看峰值算力", "每个指标都要回到体验、成本和稳定性；真实数值需在目标设备上压测。")
    metrics = [
        ("响应", "端到端时延", "从输入到结果的完整链路", CYAN, 0.82),
        ("能效", "单位任务能耗", "持续使用是否影响续航与温控", LIME, 0.68),
        ("稳定", "长时负载表现", "高频任务下是否降频或失败", BLUE, 0.75),
        ("交付", "模型适配周期", "从模型到设备可用版本的时间", "FFB45C", 0.6),
    ]
    for index, (tag, name, desc, accent, ratio) in enumerate(metrics):
        y = 2.55 + index * 0.86
        text(slide, tag, 0.8, y + 0.06, 0.65, 0.24, size=8, color=accent, bold=True)
        text(slide, name, 1.55, y, 2.1, 0.32, size=14, bold=True)
        text(slide, desc, 3.7, y + 0.03, 3.6, 0.3, size=9, color=MUTED)
        rect(slide, 7.65, y + 0.05, 3.8, 0.18, GRID, radius=True)
        rect(slide, 7.65, y + 0.05, 3.8 * ratio, 0.18, accent, radius=True)
        text(slide, "目标方向", 11.67, y, 0.75, 0.25, size=8, color=accent, bold=True, align=PP_ALIGN.RIGHT)
    rect(slide, 0.78, 6.18, 11.65, 0.58, NAVY_2, radius=True, line=GRID)
    text(slide, "注：图中进度条仅表达评估优先级，不代表真实测试结果；上线前必须补充基线、目标值和设备实测数据。", 1.0, 6.36, 11.15, 0.2, size=8, color=MUTED, align=PP_ALIGN.CENTER)

    # 06 — commercialization roadmap
    slide = base_slide(prs, 6, "Roadmap")
    slide_title(slide, "05 / Scale", "从样板客户走向规模复制", "产品、开发者和设备渠道并行推进，避免只留下单次演示。")
    phases = [
        ("PILOT", "样板验证", "锁定 3 个真实场景\n建立体验和能效基线", "可演示"),
        ("PRODUCT", "产品固化", "沉淀模型、SDK 与工具链\n缩短新设备适配周期", "可复用"),
        ("SCALE", "生态复制", "联合设备厂商认证\n形成渠道和开发者网络", "可规模"),
    ]
    for index, (tag, title_value, body, outcome) in enumerate(phases):
        x = 0.85 + index * 4.13
        accent = (CYAN, BLUE, LIME)[index]
        ellipse(slide, x, 2.65, 0.55, 0.55, accent)
        text(slide, str(index + 1), x, 2.79, 0.55, 0.18, size=8, color=NAVY, bold=True, align=PP_ALIGN.CENTER)
        if index < 2:
            line(slide, x + 0.58, 2.92, x + 4.05, 2.92, GRID, 2.0)
        text(slide, tag, x, 3.45, 2.0, 0.25, size=8, color=accent, bold=True)
        text(slide, title_value, x, 3.82, 3.05, 0.42, size=19, bold=True)
        text(slide, body, x, 4.46, 3.25, 0.78, size=10, color=MUTED)
        add_pill(slide, outcome, x, 5.55, 1.15, accent)
    text(slide, "每一阶段都要留下可复用资产，而不只是一次性成果。", 0.86, 6.48, 10.8, 0.3, size=14, bold=True)

    # 07 — close
    slide = base_slide(prs, 7, "Action")
    text(slide, "下一步", 0.72, 1.08, 2.5, 0.42, size=12, color=CYAN, bold=True)
    text(slide, "用三个真实场景\n完成端侧价值闭环", 0.7, 1.63, 7.1, 1.55, size=34, bold=True)
    actions = [
        ("01", "锁定场景", "确定用户任务、设备边界与成功指标"),
        ("02", "联合验证", "完成模型、芯片和产品体验的协同压测"),
        ("03", "形成复制", "沉淀工具链、认证规则和量产节奏"),
    ]
    for index, (num, title_value, body) in enumerate(actions):
        x = 0.75 + index * 3.18
        text(slide, num, x, 4.2, 0.5, 0.25, size=8, color=CYAN, bold=True)
        text(slide, title_value, x, 4.62, 2.6, 0.38, size=16, bold=True)
        text(slide, body, x, 5.18, 2.72, 0.62, size=9, color=MUTED)
    add_chip(slide, 10.15, 3.85, 1.75)
    text(slide, "REAL-TIME\nON DEVICE", 10.0, 6.1, 2.05, 0.52, size=9, color=LIME, bold=True, font="Bahnschrift", align=PP_ALIGN.CENTER)

    OUT.mkdir(parents=True, exist_ok=True)
    prs.save(OUTPUT)
    return OUTPUT


if __name__ == "__main__":
    result = build()
    print(result)
    print(result.stat().st_size)
