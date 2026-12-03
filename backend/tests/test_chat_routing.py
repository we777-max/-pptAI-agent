from __future__ import annotations

import pytest

from app.agent.intent import fast_intent, resolve_intent
from app.agent.service import is_chat_request


@pytest.mark.parametrize('text', [
    '你好', '这个背景怎么样？', '你有什么修改建议', '字体怎么改',
    '先不要生成PPT，聊聊思路', '我来自一家教育公司', '你能制作PPT吗',
])
def test_discussion_does_not_mutate_blank_deck(text):
    assert resolve_intent(text, (), blank=True, provider=object()) == 'chat'


def test_explicit_plan_and_contextual_handoff():
    assert fast_intent('把刚才聊的整理成PPT方案', blank=False) == 'plan'
    class Router:
        def classify_intent(self, text, history, *, blank):
            assert '用户：受众是投资人' in history
            return 'apply'
    assert resolve_intent('按刚才的来', ('用户：受众是投资人',), blank=True, provider=Router()) == 'plan'


def test_unavailable_or_invalid_router_defaults_to_chat():
    class Router:
        def classify_intent(self, *args, **kwargs):
            raise RuntimeError('unavailable')
    assert resolve_intent('开始吧', (), blank=False, provider=Router()) == 'chat'
    assert resolve_intent('我正在研究PPT', (), blank=True, provider=Router()) == 'chat'


def test_supervisor_respects_resolved_plan_on_existing_deck():
    from app.agent.tools import ToolContext, ToolExecutor, build_tool_registry
    context = ToolContext(run_id='r', request='给我蓝色风格方案', deck_summary='已有演示')
    context.artifacts['resolved_mode'] = 'plan'
    output = ToolExecutor(build_tool_registry(), context).execute('supervisor', 'inspect_request', {}).data
    assert output['intent'] == 'create_deck'


def test_questions_route_to_chat_even_with_slide_scope():
    # 之前 target_slide_id 会一票否决成修改任务，导致“你叫什么”也触发整页重写。
    assert is_chat_request(
        "你叫什么", target_slide_id="slide-2", deck_is_blank=False
    )
    assert is_chat_request(
        "第二页内容怎么是空的", target_slide_id="slide-2", deck_is_blank=False
    )
    assert is_chat_request(
        "这个方案怎么样？", target_slide_id=None, deck_is_blank=False
    )
    assert is_chat_request("你好", target_slide_id="slide-2", deck_is_blank=False)


def test_action_commands_still_route_to_tasks():
    assert not is_chat_request(
        "把第二页标题换成深色", target_slide_id="slide-2", deck_is_blank=False
    )
    # 疑问句式但包含明确动作词，仍按任务执行。
    assert not is_chat_request(
        "换成深色背景？", target_slide_id=None, deck_is_blank=False
    )
    assert not is_chat_request(
        "做一份产品发布会 PPT", target_slide_id=None, deck_is_blank=True
    )
    assert not is_chat_request(
        "在封面加上姓名魏志宇和班级24软件工程2班",
        target_slide_id="slide-1",
        deck_is_blank=False,
    )
    assert not is_chat_request(
        "补充汇报人信息", target_slide_id="slide-1", deck_is_blank=False
    )
