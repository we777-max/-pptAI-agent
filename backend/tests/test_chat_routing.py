from __future__ import annotations

from app.agent.service import is_chat_request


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
