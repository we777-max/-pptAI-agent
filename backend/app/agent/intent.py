"""Conservative routing: discussion never changes the canvas by default."""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)


def fast_intent(text: str, *, blank: bool) -> str | None:
    text = text.lower().split("\n编辑范围：", 1)[0].strip()
    # 1. Explicit deferrals, capability questions, and "how-to / asking for advice" questions
    # always stay in chat mode.
    if re.search(
        r"先不|暂不|不需要|不要(?:生成|制作|修改)|别(?:生成|修改)|能做什么|能不能做什么|怎么(?:生成|制作|修改|改|调整|换)|有什么.{0,8}建议|有啥.{0,8}建议|支持.{0,12}吗|能(?:生成|制作|帮我做|做).{0,12}吗",
        text,
    ):
        return "chat"
    # 2. Explicit PPT creation / plan / edit commands take priority over incidental question
    # words ("如何", "为什么", "有什么") that frequently appear inside slide outlines/titles.
    if re.search(
        r"(?:生成|整理|输出|写|出|做|给我).{0,16}(?:方案|大纲|提纲)|(?:方案|大纲).{0,10}(?:生成|整理|给我)",
        text,
    ):
        return "plan"
    if re.search(
        r"(?:生成|制作|创建|做一份|做个|做一个|帮我做|重做|重写|修改|替换|换成|改成|删除|添加|加上|补充|增加|写上|填上|署名|落款|放上|去掉|移除|补全|插入|调整|导出|渲染|应用)",
        text,
    ):
        return "plan" if blank else "apply"
    # 3. Remaining open-ended questions without an explicit creation/edit command stay in chat.
    if re.search(
        r"如何|为什么|有什么|有啥|什么区别|怎么样|你觉得|(?:给点|给我点?|提点|提些|求)建议|建议(?:怎么|如何|吗)|会不会",
        text,
    ):
        return "chat"
    if re.search(r"改", text):
        return "plan" if blank else "apply"
    if re.fullmatch(
        r"[\s!！。,.，~～]*(你好|您好|hello|hi|嗨|哈喽|在吗|谢谢|感谢|辛苦了|拜拜|再见)[\s!！。,.，?？~～]*",
        text,
    ):
        return "chat"
    return None


def resolve_intent(
    text: str, history: tuple[str, ...], *, blank: bool, provider
) -> str:
    intent = fast_intent(text, blank=blank)
    if intent:
        return intent
    classify = getattr(provider, "classify_intent", None)
    if callable(classify):
        try:
            intent = classify(text, history, blank=blank)
            if intent in {"chat", "plan", "apply"}:
                return "plan" if blank and intent == "apply" else intent
        except (RuntimeError, ValueError, TypeError, AttributeError):
            logger.warning(
                "Intent classification unavailable; using conservative routing"
            )
    return "chat"
