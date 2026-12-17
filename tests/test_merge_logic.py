"""Run 三思而行 regressions with fake host and provider objects.

The real thinking, scheduling, history and lifecycle hooks run without network
access. Execute with ``python -B tests/test_merge_logic.py``.
"""

import asyncio
import importlib.util
import json
import sys
import time
import types
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent / "main.py"


def install_stubs() -> None:
    """Install minimal astrbot stand-ins so main.py imports standalone."""
    pkg = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = types.SimpleNamespace(
        info=lambda *a, **k: None,
        warning=lambda *a, **k: None,
        exception=lambda *a, **k: None,
        debug=lambda *a, **k: None,
    )
    api.AstrBotConfig = dict

    event = types.ModuleType("astrbot.api.event")
    event.AstrMessageEvent = type("AstrMessageEvent", (), {})

    class _Filter:
        EventMessageType = type(
            "EventMessageType", (), {"ALL": "all", "GROUP_MESSAGE": "group"}
        )

        def event_message_type(self, *_a, **_k):
            return lambda f: f

        def on_waiting_llm_request(self, *_a, **_k):
            return lambda f: f

        def on_llm_request(self, *_a, **_k):
            return lambda f: f

        def on_llm_response(self, *_a, **_k):
            return lambda f: f

        def after_message_sent(self, *_a, **_k):
            return lambda f: f

        def on_astrbot_loaded(self, *_a, **_k):
            return lambda f: f

        def command(self, *_a, **_k):
            return lambda f: f

    event.filter = _Filter()

    comps = types.ModuleType("astrbot.api.message_components")
    for name in ("At", "File", "Forward", "Image", "Record", "Reply", "Video"):
        setattr(comps, name, type(name, (), {}))

    platform = types.ModuleType("astrbot.api.platform")
    platform.MessageType = type("MessageType", (), {"OTHER_MESSAGE": "other_message"})

    provider = types.ModuleType("astrbot.api.provider")
    provider.ProviderRequest = type("ProviderRequest", (), {})
    provider.LLMResponse = type("LLMResponse", (), {})

    agent_message = types.ModuleType("astrbot.core.agent.message")

    class TextPart:
        def __init__(self, text):
            self.text = text
            self.temporary = False

        def mark_as_temp(self):
            self.temporary = True
            return self

    agent_message.TextPart = TextPart

    star = types.ModuleType("astrbot.api.star")
    star.Context = type("Context", (), {})

    class _Star:
        def __init__(self, context):
            self.context = context

    star.Star = _Star

    registry = types.ModuleType("astrbot.core.provider.register")
    registry.provider_cls_map = {}
    pkg.api = api
    sys.modules["astrbot"] = pkg
    for mod in (api, event, comps, platform, provider, agent_message, star, registry):
        sys.modules[mod.__name__] = mod


def load_plugin():
    package = types.ModuleType("reply_merge_plugin")
    package.__path__ = [str(PLUGIN.parent)]
    sys.modules[package.__name__] = package
    spec = importlib.util.spec_from_file_location("reply_merge_plugin.main", PLUGIN)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class FakeEvent:
    """Provide the host event interface used by the real plugin hooks."""

    def __init__(
        self,
        umo="aiocqhttp:GroupMessage:1",
        sender="u1",
        private=False,
        text="hello",
        images=(),
        order=0,
        wake=True,
    ):
        self.unified_msg_origin = umo
        self._sender = sender
        self._private = private
        self._text = text
        self._images = list(images)
        self._stopped = False
        self.call_llm = False
        self.is_at_or_wake_command = wake
        self.message_obj = types.SimpleNamespace(
            session_id=umo.split(":")[-1], timestamp=order
        )
        self._extra = {}

    def get_sender_id(self):
        return self._sender

    def get_self_id(self):
        return "bot"

    def get_group_id(self):
        return "group"

    def get_platform_id(self):
        return "test"

    def is_private_chat(self):
        return self._private

    def get_sender_name(self):
        return "Test sender"

    def get_message_type(self):
        return "group_message"

    def get_platform_name(self):
        return self.unified_msg_origin.split(":", 1)[0]

    def should_call_llm(self, call_llm):
        self.call_llm = call_llm

    def get_result(self):
        return None

    def stop_event(self):
        self._stopped = True

    def is_stopped(self):
        return self._stopped

    def get_message_str(self):
        return self._text

    def get_message_outline(self):
        return self._text

    def get_messages(self):
        image_type = sys.modules["astrbot.api.message_components"].Image
        images = []
        for source in self._images:
            image = image_type()
            image.url = source
            image.file = ""
            images.append(image)
        return images

    def get_extra(self, key, default=None):
        return self._extra.get(key, default)

    def set_extra(self, key, value):
        self._extra[key] = value


def test_window_grouping(m):
    w = m.MergeWindow(
        5.0,
        60.0,
        first_message="leader text",
        leader_order=(1, 0, 0),
        leader_images=["img_leader"],
    )
    assert w.unseen == 0 and w.close_reason == "" and w.rescued is False
    w.donate((0, 0, 9), "sent before leader", [], [])
    w.donate((2, 0, 1), "sent after", ["img_after"], ["语音消息"])
    w.donate((3, 0, 1), "", ["sticker"], [])
    before, after = w.ordered_messages()
    assert [message.lines for message in before] == [["- sent before leader"]], before
    assert [message.lines for message in after] == [
        ["- sent after", "- [语音消息]"],
        ["- [图片/表情包]"],
    ], after
    assert all(isinstance(message, m.BufferedMessage) for message in w.buffer)
    # One buffer entry per message, and unseen counts donated messages.
    assert len(w.buffer) == 3 and w.unseen == 3
    w.donate((4, 0, 1), "newest", ["img_leader"], [])
    assert w.unseen == 4
    assert w.all_images() == ["img_leader", "img_after", "sticker"]
    # Truncation keeps whole messages and the newest ones.
    _, after = w.ordered_messages()
    shown = after[-2:]
    omitted = len(after) - len(shown)
    assert omitted == 1
    assert [message.lines for message in shown] == [
        ["- [图片/表情包]"],
        ["- newest"],
    ], shown
    print("grouping/ordering OK")


def test_verdict_parsing(m):
    v = m.parse_verdict("想到什么算什么\n<<wait 12>>", True, 7.0)
    assert v is not None and v[0] == "想到什么算什么" and v[4:] == ("wait", 12.0), v
    v = m.parse_verdict("说完了 <<REPLY>>", True, 7.0)
    assert v[4] == "reply" and v[5] == m.THINK_REPLY_PAUSE, v
    v = m.parse_verdict("纯独白没有决定行", True, 7.0)
    assert v[4] == "wait" and v[5] == 7.0, v
    v = m.parse_verdict('{"thought":"心里话","action":"wait","wait":18}', True, 7.0)
    assert v[0] == "心里话" and v[5] == 18.0, v
    assert m.parse_verdict("", True, 7.0) is None
    v = m.parse_verdict(
        '{"points":"一句话","summary":"说完了","questions":[],'
        '"action":"reply","wait":0}',
        False,
        7.0,
    )
    assert v is not None and v[1] == ["一句话"] and v[4] == "reply", v
    print("verdict parsing OK")


def test_scope_gate(m):
    plugin = m.SanSiErXingPlugin(None, {})
    group_ev = FakeEvent(umo="aiocqhttp:GroupMessage:1")
    private_ev = FakeEvent(umo="aiocqhttp:FriendMessage:2", private=True)
    assert plugin._debounce_enabled(group_ev)
    assert plugin._debounce_enabled(private_ev)

    both_off = m.SanSiErXingPlugin(None, {"usage_scope": "group"})
    assert both_off._debounce_enabled(group_ev)
    assert not both_off._debounce_enabled(private_ev)
    priv_only = m.SanSiErXingPlugin(None, {"usage_scope": "private"})
    assert not priv_only._debounce_enabled(group_ev)
    assert priv_only._debounce_enabled(private_ev)

    by_umo = m.SanSiErXingPlugin(
        None, {"disabled_sessions": ["aiocqhttp:GroupMessage:1"]}
    )
    assert not by_umo._debounce_enabled(group_ev)
    assert by_umo._debounce_enabled(FakeEvent(umo="aiocqhttp:GroupMessage:9"))
    by_session = m.SanSiErXingPlugin(None, {"disabled_sessions": ["1"]})
    assert not by_session._debounce_enabled(group_ev)

    by_user = m.SanSiErXingPlugin(None, {"disabled_users": ["u1"]})
    assert not by_user._debounce_enabled(group_ev)
    assert by_user._debounce_enabled(FakeEvent(sender="u2"))
    print("scope gate OK")


async def test_quality_review_and_group_decision(m):
    calls = {"main": [], "aux": [], "decision": []}
    main_started = asyncio.Event()
    auxiliary_started = asyncio.Event()

    class Provider:
        def __init__(self, name):
            self.name = name

        async def text_chat(self, **kwargs):
            calls[self.name].append(kwargs)
            if self.name == "main":
                main_started.set()
                await auxiliary_started.wait()
            else:
                auxiliary_started.set()
                await main_started.wait()
            return types.SimpleNamespace(completion_text=f"{self.name} note {len(calls[self.name])}")

    main_provider = Provider("main")
    aux_provider = Provider("aux")
    context = FakeContext()
    context.get_provider_by_id = lambda ident: {
        "main-id": main_provider,
        "aux-id": aux_provider,
    }[ident]
    context.get_using_provider_async = lambda **_kwargs: asyncio.sleep(0, result=main_provider)
    plugin = m.SanSiErXingPlugin(
        context,
        {"quality_passes": 2, "quality_provider_id": "main-id", "auxiliary_provider_id": "aux-id"},
    )
    window = m.MergeWindow(1, 10, first_message="第一句")
    window.earlier.append(m.BufferedMessage((0, 0, 0), ["此前一轮"], []))
    window.donate((1, 0, 1), "补充一句", [], [])
    note = await plugin._quality_note(FakeEvent(), window)
    assert len(calls["main"]) == 2
    assert len(calls["aux"]) == 1
    assert "第一句" in calls["aux"][0]["prompt"] and "补充一句" in calls["aux"][0]["prompt"]
    assert "recent_dialogue" not in calls["aux"][0]["prompt"]
    assert "此前一轮" not in calls["aux"][0]["prompt"]
    assert "此前一轮" in calls["main"][0]["prompt"]
    assert "辅助模型参考" in note

    async def choose(**kwargs):
        calls["decision"].append(kwargs)
        return types.SimpleNamespace(choice="reply")

    context.decision = types.SimpleNamespace(choose=choose)
    plugin.config["group_decision_provider_id"] = "judge-id"
    previous = FakeEvent(text="刚才这个笑话是谁讲的？")
    await plugin.decide_group_reply(previous)
    event = FakeEvent(wake=False)
    event.set_extra("w1_group_reply_mode", "decision")
    await plugin.bypass_group_probability(event)
    assert event.is_at_or_wake_command  # AstrBot's probability check skips the event here.
    await plugin.restore_group_wake(event)
    assert not event.is_at_or_wake_command
    await plugin.decide_group_reply(event)
    assert event.is_at_or_wake_command and not event.call_llm
    assert len(calls["decision"]) == 1
    context.get_registered_star = lambda name: types.SimpleNamespace(
        activated=True,
        star_cls=types.SimpleNamespace(
            config={}, companion_snapshot=lambda origin: {"current_game": {"phase": "playing"}}
        ),
    )
    during_game = FakeEvent(wake=False, text="这回合怎么走")
    during_game._extra["w1_group_reply_mode"] = "decision"
    await plugin.decide_group_reply(during_game)
    assert not during_game.is_at_or_wake_command
    assert len(calls["decision"]) == 1
    context.get_registered_star = lambda name: None
    assert calls["decision"][0]["state"]["current_message"]["text"] == "hello"
    assert calls["decision"][0]["state"]["recent_group_messages"][0]["text"] == previous.get_message_str()

    cached_event = FakeEvent(wake=False)
    await plugin.decide_group_reply(cached_event)
    assert cached_event.is_at_or_wake_command and not cached_event.call_llm
    assert len(calls["decision"]) == 2
    assert calls["decision"][1]["state"]["current_message"]["text"] == "hello"
    assert calls["decision"][1]["state"]["recent_group_messages"][0]["text"] == previous.get_message_str()

    skipped_event = FakeEvent(wake=False, text="这句不该接")
    skipped_event.set_extra("w1_group_reply_mode", "decision")
    context.decision.choose = lambda **_kwargs: asyncio.sleep(
        0, result=types.SimpleNamespace(choice="skip")
    )
    await plugin.decide_group_reply(skipped_event)
    assert not skipped_event.is_at_or_wake_command

    probability_event = FakeEvent(wake=False)
    probability_event._extra["w1_group_reply_mode"] = "probability"
    await plugin.bypass_group_probability(probability_event)
    assert not probability_event.is_at_or_wake_command
    await plugin.decide_group_reply(probability_event)
    assert not probability_event.is_stopped()
    assert len(calls["decision"]) == 2

    plugin.pending[m.merge_key(event)] = window
    followup = FakeEvent(wake=False, text="再补一句")
    await plugin.collect_followup(followup)
    await plugin.decide_group_reply(followup)
    assert window.buffer[-1].lines == ["- 再补一句"]
    assert not followup.is_at_or_wake_command
    assert len(calls["decision"]) == 2
    print("bounded parallel review and group decision routing OK")


async def test_group_reply_falls_back_to_current_chat(m):
    from unittest.mock import AsyncMock

    for settings, mode, verdict, should_wake in (
        ({}, "decision", "reply", True),
        ({"group_decision_provider_id": "disabled-judge"}, "decision", "skip", False),
        ({"group_decision_provider_id": "disabled-judge"}, None, "reply", True),
        ({"group_decision_enabled": True}, None, "reply", True),
        ({"group_decision_enabled": True}, "mention", "reply", False),
        ({}, None, "reply", False),
        ({}, "decision", "reply or skip", False),
    ):
        provider = FakeProvider()
        provider.text_chat = AsyncMock(return_value=types.SimpleNamespace(completion_text=verdict))
        context = FakeContext(provider)
        context.get_using_provider_async = AsyncMock(return_value=provider)
        context.decision = types.SimpleNamespace(choose=AsyncMock(side_effect=RuntimeError("disabled")))
        plugin = m.SanSiErXingPlugin(context, {**settings, "group_interjection_percent": 0})
        event = FakeEvent(wake=False, text="晚上带什么？")
        event.set_extra("w1_group_reply_mode", mode)
        await plugin.bypass_group_probability(event)
        await plugin.restore_group_wake(event)
        await plugin.decide_group_reply(event)

        assert event.is_at_or_wake_command is should_wake
        if mode == "mention" or (mode is None and not settings):
            provider.text_chat.assert_not_awaited()
            continue
        context.get_using_provider_async.assert_awaited_once_with(umo=event.unified_msg_origin)
        provider.text_chat.assert_awaited_once()
        request = provider.text_chat.await_args.kwargs
        assert json.loads(request["prompt"])["current_message"]["text"] == "晚上带什么？"
        assert "interject" not in request["system_prompt"]
        if settings.get("group_decision_provider_id"):
            context.decision.choose.assert_awaited_once()
        else:
            context.decision.choose.assert_not_awaited()
        if should_wake:
            assert not event.call_llm
            assert event.get_extra(m.GROUP_REPLY_DECISION)[0] == "reply"
            bot_result = types.SimpleNamespace(get_plain_text=lambda: "带一把伞。")
            event.get_result = lambda: bot_result
            await plugin.remember_group_reply(event)
            assert plugin._group_dialogue[plugin._group_key(event)][-1].text == "带一把伞。"


async def test_group_interjection(m):
    from unittest.mock import patch

    context = FakeContext()
    verdict = "interject"
    calls = []

    async def choose(**kwargs):
        calls.append(kwargs)
        return types.SimpleNamespace(choice=verdict)

    context.decision = types.SimpleNamespace(choose=choose)
    plugin = m.SanSiErXingPlugin(context, {"group_decision_provider_id": "judge-id"})

    async def dispatch(sender, *, wake=False, group="room"):
        event = FakeEvent(sender=sender, wake=wake, text="大家周末都去哪玩？")
        event.get_group_id = lambda: group
        event.set_extra("w1_group_reply_mode", "decision")
        await plugin.bypass_group_probability(event)
        assert event.is_at_or_wake_command
        await plugin.restore_group_wake(event)
        await plugin.decide_group_reply(event)
        return event

    with (
        patch.object(m.random, "random", side_effect=[0.02, 0.019, 0.0, 0.0]) as draw,
        patch.object(m.logger, "info") as log,
    ):
        assert not (await dispatch("first")).is_at_or_wake_command
        accepted = await dispatch("second")
        assert accepted.is_at_or_wake_command and not accepted.call_llm
        assert accepted.get_extra(m.GROUP_REPLY_DECISION)[0] == "interject"
        accepted.set_extra("_reply_merge_window", m.MergeWindow(1, 10, first_message="周末"))
        req = request("大家周末都去哪玩？")
        await plugin.merge_tail(accepted, req)
        assert req.prompt == "大家周末都去哪玩？"
        assert any(part.temporary and "在群聊中主动接话" in part.text for part in req.extra_user_content_parts)
        assert (await dispatch("second")).get_extra(m.GROUP_REPLY_DECISION)[0] == "interject"
        assert (await dispatch("fourth", group="other")).get_extra(m.GROUP_REPLY_DECISION)[0] == "interject"

        verdict = "reply"
        assert (await dispatch("fifth")).is_at_or_wake_command
        verdict = "skip"
        assert not (await dispatch("sixth", group="quiet")).is_at_or_wake_command
        calls_before_mention = len(calls)
        assert (await dispatch("seventh", wake=True)).is_at_or_wake_command
        assert len(calls) == calls_before_mention

        plugin.config["group_interjection_percent"] = 0
        verdict = "interject"
        assert not (await dispatch("eighth", group="disabled")).is_at_or_wake_command
        assert "interject" not in calls[-1]["criteria"]
        assert draw.call_count == 4
        messages = [call.args[0] for call in log.call_args_list]
        for status in (
            "调用模型：第 1 次判断，共 1 条连发",
            "已判断：适合插话，概率未命中",
            "已判断：主动插话",
            "已判断：进入回复流程",
            "已判断：保持安静",
            "未调用：消息已明确唤醒",
        ):
            assert f"[三思而行] 群聊决策 {status}" in messages
    print("group interjections honor the verdict and draw without a cooldown OK")


async def test_group_decision_batches_before_and_during_judgment(m):
    first_call = asyncio.Event()
    second_call = asyncio.Event()
    release = asyncio.Event()
    release_second = asyncio.Event()
    calls = []

    async def choose(**kwargs):
        calls.append(kwargs["state"])
        if len(calls) == 1:
            first_call.set()
            await release.wait()
            return types.SimpleNamespace(choice="skip")
        second_call.set()
        await release_second.wait()
        return types.SimpleNamespace(choice="reply")

    context = FakeContext()
    context.decision = types.SimpleNamespace(choose=choose)
    plugin = m.SanSiErXingPlugin(context, {
        "group_decision_provider_id": "judge", "min_wait": 0.04, "max_wait": 0.04,
        "quality_passes": 0, "enable_thinking": False,
    })
    leader = FakeEvent(wake=False, text="还有一件事", order=1)
    followup = FakeEvent(wake=False, text="是你刚讲的那个", order=2)
    late = FakeEvent(wake=False, text="你会怎么处理？", order=3)
    after = FakeEvent(wake=False, text="补一下我的限制", order=4)

    async def run_leader():
        await plugin.decide_group_reply(leader)
        await plugin.hold_window(leader)

    task = asyncio.create_task(run_leader())
    await asyncio.sleep(0)
    await plugin.decide_group_reply(followup)
    await asyncio.wait_for(first_call.wait(), 1)
    await plugin.decide_group_reply(late)
    release.set()
    await asyncio.wait_for(second_call.wait(), 1)
    follow_on = asyncio.create_task(plugin.decide_group_reply(after))
    await asyncio.sleep(0)
    assert not follow_on.done()
    release_second.set()
    await asyncio.wait_for(follow_on, 1)
    await asyncio.wait_for(task, 1)

    assert [[entry["text"] for entry in state["current_messages"]] for state in calls] == [
        [leader.get_message_str(), followup.get_message_str()],
        [leader.get_message_str(), followup.get_message_str(), late.get_message_str()],
    ]
    assert all(state["recent_group_messages"] == [] for state in calls)
    assert leader.is_at_or_wake_command and not followup.is_at_or_wake_command and not late.is_at_or_wake_command
    window = leader.get_extra("_reply_merge_window")
    assert [message.lines[0] for message in window.all_messages()] == [
        "- 还有一件事", "- 是你刚讲的那个", "- 你会怎么处理？", "- 补一下我的限制",
    ]
    assert not plugin._group_batches
    req = request(leader.get_message_str())
    await plugin.merge_tail(leader, req)
    assert all(req.prompt.count(event.get_message_str()) == 1 for event in (leader, followup, late, after))
    print("group decision batches fragments and rejudges changed input once OK")


async def test_explicit_wake_adopts_group_batch(m):
    called = []

    async def choose(**kwargs):
        called.append(kwargs)
        return types.SimpleNamespace(choice="skip")

    context = FakeContext()
    context.decision = types.SimpleNamespace(choose=choose)
    plugin = m.SanSiErXingPlugin(context, {"group_decision_provider_id": "judge"})
    leader = FakeEvent(wake=False, text="帮我看看", order=1)
    wake = FakeEvent(wake=True, text="就刚才那件事", order=2)
    task = asyncio.create_task(plugin.decide_group_reply(leader))
    await asyncio.sleep(0)
    await plugin.decide_group_reply(wake)
    await asyncio.wait_for(task, 1)
    window = wake.get_extra(m.GROUP_PREPARED_WINDOW)
    assert [message.lines[0] for message in window.all_messages()] == ["- 帮我看看", "- 就刚才那件事"]
    assert wake.is_at_or_wake_command and not leader.is_at_or_wake_command and not called
    print("explicit group wake adopts the pending text without a decision call OK")


async def test_group_decision_reopens_quiet_verdict_and_recognizes_direct_turns(m):
    calls = []
    first_verdict = asyncio.Event()

    async def choose(**kwargs):
        calls.append([msg["text"] for msg in kwargs["state"]["current_messages"]])
        first_verdict.set()
        return types.SimpleNamespace(choice="skip")

    context = FakeContext()
    context.decision = types.SimpleNamespace(choose=choose)
    plugin = m.SanSiErXingPlugin(context, {"group_decision_provider_id": "judge"})
    leader = FakeEvent(wake=False, text="这边雪好大", order=1)
    fragment = FakeEvent(wake=False, text="周末还能过去吗？", order=2)
    task = asyncio.create_task(plugin.decide_group_reply(leader))
    await asyncio.wait_for(first_verdict.wait(), 1)
    await asyncio.sleep(0)
    assert not task.done()
    await plugin.decide_group_reply(fragment)
    await asyncio.wait_for(task, 1)
    assert calls == [[leader.get_message_str()], [leader.get_message_str(), fragment.get_message_str()]]
    assert not leader.is_at_or_wake_command and not fragment.is_at_or_wake_command

    bot_message = m.GroupMessage(m.time.time(), "bot", "bot", "机器人", "我在呢，你想说什么？", reply_to_sender_id="u1")
    plugin._remember_group_message(leader, bot_message)
    direct = FakeEvent(wake=False, text="你看下雪", order=3)
    await plugin.decide_group_reply(direct)
    assert direct.is_at_or_wake_command and len(calls) == 2
    plugin._claim_group_window(direct)

    capability = FakeEvent(wake=False, text="我可以给你做一个插件，让你短时间和自己对话", order=4)
    await plugin.decide_group_reply(capability)
    assert capability.is_at_or_wake_command and len(calls) == 2
    plugin._claim_group_window(capability)

    other = FakeEvent(wake=False, text="我也能装一个吗？", sender="u2", order=5)
    await plugin.decide_group_reply(other)
    peer_reply = FakeEvent(wake=False, text="我可以给你装一个插件", order=6)
    await plugin.decide_group_reply(peer_reply)
    assert not peer_reply.is_at_or_wake_command and calls[-1] == [peer_reply.get_message_str()]
    print("negative group verdicts wait for a final continuation and direct turns bypass interjection OK")


async def test_group_context_and_reply_guidance(m):
    now = m.time.time()
    calls = []

    async def choose(**kwargs):
        calls.append(kwargs)
        return types.SimpleNamespace(choice="reply")

    def row(ident, seconds_ago, role, text):
        return types.SimpleNamespace(
            id=ident, created_at=now - seconds_ago, sender_id="bot" if role == "bot" else "u1",
            sender_name="Bot" if role == "bot" else "Member",
            content={"type": role, "message": [{"type": "plain", "text": text}]},
        )

    async def get_history(platform_id, origin, *, page_size):
        assert (platform_id, origin, page_size) == ("test", "aiocqhttp:GroupMessage:1", 24)
        return [
            row(10, 86400, "bot", "更早的群消息"),
            row(11, 10, "user", "讲讲发布前的检查"),
            row(12, 5, "bot", "先检查依赖，再检查权限"),
            row(13, 1, "user", "那第二项呢？"),
            row(14, 0, "user", "之后才到达的新消息"),
        ]

    context = FakeContext()
    context.decision = types.SimpleNamespace(choose=choose)
    context.message_history_manager = types.SimpleNamespace(get=get_history)
    plugin = m.SanSiErXingPlugin(context, {
        "group_decision_provider_id": "judge", "group_bot_aliases": ["小星"],
        "group_decision_prompt": "群友喊小星是在找你。",
    })
    previous = FakeEvent(text="讲讲发布前的检查")
    previous.set_extra("_current_platform_message_history_id", 11)
    await plugin.decide_group_reply(previous)
    previous.get_result = lambda: types.SimpleNamespace(get_plain_text=lambda: "先检查依赖，再检查权限")
    await plugin.remember_group_reply(previous)

    event = FakeEvent(wake=False, text="那第二项呢？")
    event.set_extra("_current_platform_message_history_id", 13)
    quoted = m.Reply()
    quoted.sender_id, quoted.sender_nickname, quoted.message_str = "bot", "小星", "先检查依赖，再检查权限"
    event.get_messages = lambda: [quoted]
    await plugin.decide_group_reply(event)
    state = calls[0]["state"]
    assert "群友喊小星是在找你。" in calls[0]["question"]
    assert state["bot_aliases"] == ["小星"]
    assert state["current_message"]["quote"]["sender_id"] == "bot"
    assert [entry["text"] for entry in state["recent_group_messages"]] == [
        "更早的群消息", "讲讲发布前的检查", "先检查依赖，再检查权限",
    ]
    assert state["recent_group_messages"][-1]["reply_to_sender_id"] == "u1"
    assert all("seconds_ago" not in entry for entry in state["recent_group_messages"])

    event.set_extra("_reply_merge_window", plugin._new_window(event))
    req = request(event.get_message_str())
    await plugin.merge_tail(event, req)
    assert req.prompt == event.get_message_str()
    guidance = req.extra_user_content_parts[0]
    assert guidance.temporary and "延续与你的对话" in guidance.text
    assert "先检查依赖，再检查权限" in guidance.text

    other = FakeEvent(wake=False, text="你来看看")
    other.set_extra("w1_group_reply_mode", "decision")
    other.message_obj.raw_message = {"mentions": {"state": "known", "userIds": ["u2"]}}
    await plugin.decide_group_reply(other)
    assert not other.is_at_or_wake_command and len(calls) == 1

    plugin.config["decision_provider_id"] = "merge-judge"
    await plugin._think(event, event.get_message_str(), plugin._new_window(event), elapsed=2, remaining=10)
    assert calls[-1]["provider_id"] == "merge-judge"
    assert calls[-1]["state"]["recent_group_messages"] == state["recent_group_messages"]
    print("group history, quote routing, custom prompt and contextual reply OK")


async def test_group_broadcast_followup_and_name_call(m):
    provider_calls = []

    async def skip(**kwargs):
        provider_calls.append(kwargs)
        return types.SimpleNamespace(choice="skip")

    broadcast = "早上的群消息。" + "今日有几件事。" * 50 + "其中一地发生了5.8级地震。"

    async def history(*args, **kwargs):
        return [types.SimpleNamespace(
            id=1, created_at=m.time.time() - 86400, sender_id="bot", sender_name="bot",
            content={"type": "bot", "message": [{"type": "plain", "text": broadcast}]},
        )]

    context = FakeContext()
    context.decision = types.SimpleNamespace(choose=skip)
    context.message_history_manager = types.SimpleNamespace(get=history)
    plugin = m.SanSiErXingPlugin(context, {
        "group_decision_provider_id": "judge", "decision_provider_id": "judge",
        "group_bot_aliases": ["神圣发布"], "group_interjection_percent": 0,
    })
    unrelated = FakeEvent(wake=False, text="你说为啥这张发票开不了")
    await plugin.decide_group_reply(unrelated)
    assert not unrelated.is_at_or_wake_command and len(provider_calls) == 1
    plugin._group_dialogue.clear()

    followup = FakeEvent(wake=False, text="你说为啥5.8级地震还会是重大伤亡")
    await plugin.decide_group_reply(followup)
    assert followup.is_at_or_wake_command and len(provider_calls) == 1
    assert "5.8级地震" in followup.get_extra(m.GROUP_REPLY_DECISION)[1][-1]["text"]

    call = FakeEvent(wake=False, text="神圣发布！")
    context.decision = None
    await plugin.decide_group_reply(call)
    assert call.is_at_or_wake_command and call.get_extra(m.GROUP_ALIAS_CALL)
    window = plugin._new_window(call)
    verdict = await plugin._think(call, window.first_message, window, elapsed=1, remaining=9)
    assert verdict.action == "reply" and not context.provider.calls
    call.set_extra("_reply_merge_window", window)
    req = request(call.get_message_str())
    await plugin.merge_tail(call, req)
    assert req.prompt == call.get_message_str()
    assert any(
        part.temporary and '名字是 ["神圣发布"]' in part.text
        and "只是喊你的名字" in part.text
        for part in req.extra_user_content_parts
    )

    addressed = FakeEvent(wake=False, text="神圣发布，前面那件事怎么看？")
    await plugin.decide_group_reply(addressed)
    assert addressed.is_at_or_wake_command and not addressed.get_extra(m.GROUP_ALIAS_CALL)

    context.decision = types.SimpleNamespace(choose=skip)
    about = FakeEvent(wake=False, text="神圣发布这个机器人怎么没回复你？")
    await plugin.decide_group_reply(about)
    assert not about.is_at_or_wake_command and len(provider_calls) == 1
    sampled = about.get_extra(m.GROUP_MESSAGE)
    for index in range(15):
        plugin._remember_group_message(about, m.GroupMessage(
            sampled.timestamp - 100000 + index, "member", "u2", "Member", f"消息 {index}",
        ))
    history_window = await plugin._recent_group_messages(about, sampled)
    assert len(history_window) == m.GROUP_CONTEXT_MESSAGES
    assert history_window[0].text == "消息 7"
    print("broadcast follow-ups and configured name calls preserve their intent OK")


async def test_followup_during_quality_review(m):
    entered = asyncio.Event()
    cancelled = asyncio.Event()
    plugin = m.SanSiErXingPlugin(
        None, {"enable_thinking": False, "min_wait": 0.01, "max_wait": 0.01}
    )
    leader = FakeEvent(text="第一句")

    async def review(_event, window):
        if window.review_attempts == 1:
            assert len(window.all_messages()) == 1
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        assert len(window.all_messages()) == 2
        return "把纠正后的意思接好"

    plugin._quality_note = review
    task = asyncio.create_task(plugin.hold_window(leader))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        followup = FakeEvent(text="补充一句")
        at = sys.modules["astrbot.api.message_components"].At()
        at.qq, at.name = "other", "小蓝"
        followup.get_messages = lambda: [at]
        await plugin.collect_followup(followup)
        await asyncio.wait_for(task, 1)
        assert cancelled.is_set()
        req = request("第一句")
        await plugin.merge_tail(leader, req)
        assert "补充一句" in req.prompt
        review_text = req.extra_user_content_parts[0].text
        assert "把纠正后的意思接好" in review_text and "只看过" not in review_text
        packet = leader.get_extra(m.MERGED_DIALOGUE)
        assert packet["text"] == "第一句\n补充一句"
        assert packet["messages"][-1]["mentions"] == ({"id": "other", "name": "小蓝"},)
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    print("follow-up during review refreshes advice and publishes clean input OK")


def test_stale_reply_discard(m):
    plugin = m.SanSiErXingPlugin(None, {})
    old_window = m.MergeWindow(5.0, 60.0, first_message="old")
    other_window = m.MergeWindow(5.0, 60.0, first_message="other")
    new_window = m.MergeWindow(5.0, 60.0, first_message="new")
    key = "aiocqhttp:GroupMessage:1:u1"
    stale_event = FakeEvent()
    stale_event.set_extra("_reply_merge_from_window", old_window)
    plugin.inflight[key] = (old_window, 0.0)
    # Two stale windows may be pending at once; blanking one keeps the
    # other marked.
    plugin.stale[key] = {old_window, other_window}

    class Resp:
        completion_text = "old reply"

    resp = Resp()
    asyncio.run(plugin.drop_stale_reply(stale_event, resp))
    assert resp.completion_text == "", resp.completion_text
    assert key not in plugin.inflight
    assert plugin.stale[key] == {other_window}

    # A live (non-stale) reply passes through untouched.
    live_event = FakeEvent()
    live_event.set_extra("_reply_merge_from_window", new_window)
    resp = Resp()
    asyncio.run(plugin.drop_stale_reply(live_event, resp))
    assert resp.completion_text == "old reply"
    # Events without our marker are ignored entirely.
    resp = Resp()
    asyncio.run(plugin.drop_stale_reply(FakeEvent(), resp))
    assert resp.completion_text == "old reply"
    print("stale reply discard OK")


def test_stale_content_rides(m):
    """A window opened over an in-flight request carries its content.

    The blanked reply's whole turn is dropped from the host history, so
    the stale burst must ride with the newer window or it is never
    answered at all.
    """
    settle, pause = m.THINK_SETTLE_SECONDS, m.THINK_REPLY_PAUSE
    m.THINK_SETTLE_SECONDS = 0.05
    m.THINK_REPLY_PAUSE = 0.05
    try:
        plugin = m.SanSiErXingPlugin(
            None,
            {
                "min_wait": 1,
                "max_wait": 2,
                "max_window": 30,
                "enable_thinking": True,
                "think_context": False,
                "think_style": "",
            },
        )
        event = FakeEvent()
        key = m.merge_key(event)
        inflight_window = m.MergeWindow(
            1.0, 30.0, first_message="stale leader", leader_images=["img_stale"]
        )
        inflight_window.donate((1, 0, 1), "stale follow-up", [], [])
        plugin.inflight[key] = (inflight_window, time.monotonic())

        async def fake_think(
            event, first_message, window, elapsed=0.0, remaining=0.0, style_context=""
        ):
            return m.Verdict([], "", [], "reply", 0.0)

        plugin._think = fake_think
        asyncio.run(plugin.hold_window(event))

        new_window = event.get_extra("_reply_merge_window")
        assert isinstance(new_window, m.MergeWindow)
        assert plugin.stale[key] == {inflight_window}
        # The stale burst rides whole: leader text and follow-up, plus its
        # image, emptied out of the dead window so nothing answers twice.
        assert [message.lines for message in new_window.earlier] == [
            ["- stale leader"],
            ["- stale follow-up"],
        ], new_window.earlier
        assert len(new_window.earlier) == 2
        assert new_window.all_images() == ["img_stale"]
        assert inflight_window.rescued is True
        assert not inflight_window.buffer and inflight_window.first_message == ""
    finally:
        m.THINK_SETTLE_SECONDS = settle
        m.THINK_REPLY_PAUSE = pause
    print("stale content rides OK")


def test_lazy_loop(m):
    """Drive the real leader loop with a stubbed think pass.

    A burst of leader + one follow-up must cost exactly two passes: the
    eager first pass and the one final pass at the deadline — the stray
    follow-up must NOT trigger a pass of its own, and the window must
    still close on the quiet deadline with everything read.
    """
    settle, pause = m.THINK_SETTLE_SECONDS, m.THINK_REPLY_PAUSE
    m.THINK_SETTLE_SECONDS = 0.05
    m.THINK_REPLY_PAUSE = 0.05
    try:
        plugin = m.SanSiErXingPlugin(
            None,
            {
                "min_wait": 1,
                "max_wait": 2,
                "max_window": 30,
                "enable_thinking": True,
                "think_context": False,
                "think_style": "",
            },
        )
        event = FakeEvent()
        key = m.merge_key(event)
        window = m.MergeWindow(1.0, 30.0, first_message="hello")
        plugin.pending[key] = window

        calls = []

        async def fake_think(
            event, first_message, window, elapsed=0.0, remaining=0.0, style_context=""
        ):
            calls.append(window.unseen)
            if len(calls) == 1:
                return m.Verdict([], "", [], "wait", 3.0)
            return m.Verdict([], "", [], "reply", 0.0)

        plugin._think = fake_think

        async def donate_later():
            await asyncio.sleep(0.4)
            window.donate((2, 0, 1), "follow-up", [], [])

        async def scenario():
            donator = asyncio.create_task(donate_later())
            await plugin._hold_window(key, event, window, True)
            await donator

        asyncio.run(scenario())
        # First pass read the leader; the lazy slide kept the follow-up
        # unread; the final pass at the deadline read it and said reply.
        assert calls == [0, 1], calls
        assert window.close_reason == "quiet", window.close_reason
        assert window.unseen == 0 and len(window.thoughts) == 2
        assert key not in plugin.pending
    finally:
        m.THINK_SETTLE_SECONDS = settle
        m.THINK_REPLY_PAUSE = pause
    print("lazy loop OK")


class FakeProvider:
    """Capture real thought requests and delegate completion to a test callback."""

    provider_config = {"modalities": ["image"]}

    def __init__(self, callback=None):
        self.calls = []
        self.callback = callback

    async def text_chat(self, **kwargs):
        self.calls.append(kwargs)
        if self.callback is not None:
            return await self.callback(len(self.calls), kwargs)
        return types.SimpleNamespace(completion_text="A useful thought <<reply>>")


class FakeContext:
    """Provide in-memory provider selection, history and runner configuration."""

    def __init__(self, provider=None, history=(), runner="local"):
        self.provider = provider or FakeProvider()
        self.history = list(history)
        self.runner = runner
        self.conversation_manager = self

    async def get_using_provider_async(self, **_kwargs):
        return self.provider

    async def get_curr_conversation_id(self, _umo):
        return "conversation"

    async def get_conversation(self, _umo, _conversation_id):
        return types.SimpleNamespace(history=json.dumps(self.history))

    def get_config(self, **_kwargs):
        return {"agent_runner": {"runner_type": self.runner}}


def request(prompt="hello", images=()):
    """Build the mutable request fields shared by merge-tail scenarios.

    Args:
        prompt: Leader text already prepared by the host.
        images: Leader image references already prepared by the host.

    Returns:
        An independent request double.
    """
    return types.SimpleNamespace(
        prompt=prompt, image_urls=list(images), extra_user_content_parts=[], func_tool=None
    )


async def test_decision_model_routes_text_and_keeps_image_thinking(m):
    decisions = []

    async def choose(**kwargs):
        decisions.append(kwargs)
        if len(decisions) == 1:
            return types.SimpleNamespace(choice="wait_short")
        raise RuntimeError("Simulated decision provider failure")

    context = FakeContext()
    context.decision = types.SimpleNamespace(choose=choose)
    plugin = m.SanSiErXingPlugin(context, {"decision_provider_id": " merge-judge ", "think_context": False})
    window = m.MergeWindow(1, 20, first_message="第一句")
    window.donate((1, 0, 1), "下一句", [], [])
    event = FakeEvent()

    verdict = await plugin._think(event, window.first_message, window, elapsed=2, remaining=18)
    assert (verdict.action, verdict.wait, m.format_thought(verdict)) == ("wait", 12, "")
    assert decisions[0]["provider_id"] == "merge-judge"
    assert decisions[0]["state"]["current_messages"] == ["- 第一句", "- 下一句"]
    assert not context.provider.calls

    verdict = await plugin._think(event, window.first_message, window, elapsed=2, remaining=18)
    assert verdict.action == "reply" and len(context.provider.calls) == 1

    window.donate((2, 0, 1), "有图", ["image-reference"], [])
    verdict = await plugin._think(event, window.first_message, window, elapsed=2, remaining=18)
    assert verdict.action == "reply" and len(decisions) == 2
    assert context.provider.calls[-1]["image_urls"] == ["image-reference"]


async def test_real_think_unseen(m):
    """Keep donations made during a real provider call unread until a later pass.

    Args:
        m: Imported plugin module.
    """
    for outcome in ("success", "exception", "invalid"):
        first_started = asyncio.Event()
        finish_first = asyncio.Event()
        second_started = asyncio.Event()
        finish_second = asyncio.Event()

        async def complete(index, _kwargs):
            if index == 1:
                first_started.set()
                await finish_first.wait()
                if outcome == "exception":
                    raise RuntimeError("Simulated provider failure")
                raw = "" if outcome == "invalid" else "First thought <<reply>>"
                return types.SimpleNamespace(completion_text=raw)
            second_started.set()
            await finish_second.wait()
            return types.SimpleNamespace(completion_text="Second thought <<reply>>")

        provider = FakeProvider(complete)
        plugin = m.SanSiErXingPlugin(
            FakeContext(provider),
            {"min_wait": 0.02, "max_wait": 0.03, "think_context": False, "quality_passes": 0},
        )
        event = FakeEvent()
        key = m.merge_key(event)
        window = m.MergeWindow(0.02, 2, first_message="leader")
        window.donate((1, 0, 1), "before provider", ["seed-image"], [])
        plugin.pending[key] = window
        leader = asyncio.create_task(plugin._hold_window(key, event, window, True))
        try:
            await asyncio.wait_for(first_started.wait(), 1)
            window.donate((2, 0, 2), "during provider", ["late-image"], [])
            finish_first.set()
            await asyncio.wait_for(second_started.wait(), 1)
            assert "during provider" not in provider.calls[0]["prompt"]
            assert "during provider" in provider.calls[1]["prompt"]
            assert provider.calls[0]["image_urls"] == ["seed-image"]
            if outcome == "success":
                assert window.unseen == 1
                assert window.think_images_seen == {"seed-image"}
                assert provider.calls[1]["image_urls"] == ["late-image"]
                assert "First thought" in provider.calls[1]["prompt"]
            else:
                assert window.unseen == 2
                assert window.think_images_seen == set()
                assert provider.calls[1]["image_urls"] == ["seed-image", "late-image"]
                assert window.thoughts[0].action == "fallback"
            finish_second.set()
            await asyncio.wait_for(leader, 1)
            assert window.unseen == 0
            assert window.think_images_seen == {"seed-image", "late-image"}
            assert len(provider.calls) == 2
            assert key not in plugin.pending
        finally:
            finish_first.set()
            finish_second.set()
            if not leader.done():
                leader.cancel()
            await asyncio.gather(leader, return_exceptions=True)
    print("real think donation and failure retries OK")


async def test_hard_cap_budget(m):
    """Bound context, queue and model awaits by the same window budget.

    Args:
        m: Imported plugin module.
    """
    for stage in ("style", "history", "queue", "model", "combined"):
        cancelled = asyncio.Event()
        model_entered = asyncio.Event()

        async def complete(_index, _kwargs):
            model_entered.set()
            try:
                await asyncio.sleep(0.14 if stage == "combined" else 2)
            finally:
                cancelled.set()
            return types.SimpleNamespace(completion_text="Done <<reply>>")

        plugin = m.SanSiErXingPlugin(
            FakeContext(FakeProvider(complete)),
            {
                "min_wait": 0,
                "max_wait": 0.01,
                "think_context": stage == "history",
                "think_style": "Test voice",
            },
        )
        plugin._think_gate = asyncio.Semaphore(1)
        event = FakeEvent()
        key = m.merge_key(event)
        window = m.MergeWindow(0.01, 1, first_message="leader")
        budget = 0.2 if stage == "combined" else 0.08
        window.hard_cap = time.monotonic() + budget
        plugin.pending[key] = window

        async def slow_lookup(_event):
            try:
                await asyncio.sleep(2)
            finally:
                cancelled.set()
            return "Slow context"

        if stage == "style":
            plugin._style_context = slow_lookup
        elif stage == "history":
            plugin._history_block = slow_lookup
        queued = stage in ("queue", "combined")
        releaser = None
        if queued:
            await plugin._think_gate.acquire()
            if stage == "combined":

                async def release_gate():
                    await asyncio.sleep(0.14)
                    plugin._think_gate.release()

                releaser = asyncio.create_task(release_gate())
        started = time.monotonic()
        try:
            await asyncio.wait_for(plugin._hold_window(key, event, window, True), 1)
            elapsed = time.monotonic() - started
            assert elapsed < budget + 0.055, (stage, elapsed, budget)
            assert window.close_reason == "hard_cap", (stage, window.close_reason)
            assert key not in plugin.pending
            if stage == "queue":
                assert not model_entered.is_set()
                assert plugin._think_gate.locked()
                plugin._think_gate.release()
            else:
                assert cancelled.is_set(), stage
            if stage in ("style", "history"):
                assert not model_entered.is_set()
            elif stage in ("model", "combined"):
                assert model_entered.is_set()
            # Acquire and release after timeout to prove cancellation restored capacity.
            await asyncio.wait_for(plugin._think_gate.acquire(), 0.1)
            assert plugin._think_gate.locked()
            plugin._think_gate.release()
            assert not plugin._think_gate.locked()
        finally:
            if releaser is not None:
                await releaser
    print("shared hard-cap budget and gate cancellation OK")


async def test_history_cleanup(m):
    """Remove only genuine user thought blocks while keeping message bodies.

    Args:
        m: Imported plugin module.
    """
    plugin = m.SanSiErXingPlugin(None, {})
    event = FakeEvent()
    window = m.MergeWindow(
        1, 10, first_message="current leader", leader_order=(5, 0, 0)
    )
    window.earlier = [m.BufferedMessage((1, 0, 0), ["- earlier body"], [])]
    window.donate((3, 0, 0), "before body", [], [])
    window.donate((6, 0, 0), "followup body", [], [])
    window.thoughts = [m.Verdict([], "", [], "reply", 0, "PRIVATE_NEW_THOUGHT")]
    window.waits = [0]
    event.set_extra("_reply_merge_window", window)
    req = request("current leader")
    await plugin.merge_tail(event, req)
    (draft,) = req.extra_user_content_parts
    assert draft.temporary
    assert f"[reply_merge:thought:{window.nonce}]\n" in draft.text
    assert f"\n[/reply_merge:thought:{window.nonce}]" in draft.text
    assert "PRIVATE_NEW_THOUGHT" not in req.prompt
    old_header = (
        "[以下是你在回复前对这位用户这句话的内心思考（校验码 deadbeef），帮助理解]\n"
        "PRIVATE_OLD_THOUGHT"
    )
    legacy = (
        "old leader\n\n"
        + old_header
        + "\n\n[以下是这位用户更早发来、但上一轮没能回复的内容（校验码 deadbeef），也请回应]\n"
        "- old earlier\n\n"
        "[以下是这位用户在最后这条消息之前先发出的内容（校验码 deadbeef），顺序在先]\n"
        "- old before\n\n"
        "[以下是这位用户在这条消息之后紧接着连发的后续内容（校验码 deadbeef），请合并]\n"
        "- old followup"
    )
    ordinary = "[以下是用户自己写的说明]\nordinary user body"
    assistant = old_header + "\nassistant continuation"
    malformed = "[以下是你在回复前对" + "内心思考（校验码 abcdef12）xxxxxxxxxx" * 4000
    plugin.context = FakeContext(
        history=[
            {"role": "user", "content": req.prompt},
            {"role": "user", "content": legacy},
            {"role": "user", "content": ordinary},
            {"role": "assistant", "content": assistant},
            {"role": "user", "content": malformed},
        ]
    )
    history = await plugin._history_block(event)
    lines = history.splitlines()
    assert len(lines) == 5, history
    assert "PRIVATE_NEW_THOUGHT" not in lines[0]
    for body in ("current leader", "earlier body", "before body", "followup body"):
        assert body in lines[0], history
    assert "reply_merge:thought:" not in lines[0]
    assert "PRIVATE_OLD_THOUGHT" not in lines[1]
    for body in ("old leader", "old earlier", "old before", "old followup"):
        assert body in lines[1], history
    assert "校验码" not in lines[1]
    assert "[以下是用户自己写的说明]" in lines[2]
    assert "ordinary user body" in lines[2]
    assert lines[3].startswith("你：")
    assert old_header.replace("\n", " / ") in lines[3]
    assert "assistant continuation" in lines[3]
    assert malformed[:80] in lines[4]
    print("bounded thought markers and legacy history cleanup OK")


async def test_image_message_ownership(m):
    """Keep images with whole selected messages and restore sending order.

    Args:
        m: Imported plugin module.
    """
    for forward in (True, False):
        for limit in (1, 2):
            plugin = m.SanSiErXingPlugin(
                None, {"max_followups": limit, "forward_images": forward}
            )
            event = FakeEvent()
            window = m.MergeWindow(
                1,
                10,
                first_message="leader body",
                leader_order=(5, 0, 0),
                leader_images=["leader-image"],
            )
            window.earlier = [
                m.BufferedMessage((1, 0, 0), ["- earlier"], ["earlier-image"])
            ]
            window.donate((9, 0, 0), "latest pair", ["latest-a", "latest-b"], ["文件"])
            window.donate((2, 0, 0), "before", ["before-image"], [])
            window.donate((7, 0, 0), "old omitted", ["omitted-image"], [])
            window.donate((8, 0, 0), "", ["middle-image"], [])
            assert window.all_images() == [
                "earlier-image",
                "before-image",
                "leader-image",
                "omitted-image",
                "middle-image",
                "latest-a",
                "latest-b",
            ]
            event.set_extra("_reply_merge_window", window)
            req = request("leader body", ["leader-image"])
            await plugin.merge_tail(event, req)
            expected = ["leader-image"]
            if forward:
                expected = ["earlier-image", "before-image", "leader-image"]
                if limit == 2:
                    expected.append("middle-image")
                expected.extend(["latest-a", "latest-b"])
            assert req.image_urls == expected, (forward, limit, req.image_urls)
            assert "old omitted" not in req.prompt
            assert "latest pair" in req.prompt and "- [文件]" in req.prompt
            assert ("- [图片/表情包]" in req.prompt) is (limit == 2)
            assert (
                req.prompt.index("- earlier")
                < req.prompt.index("- before")
                < req.prompt.index("leader body")
            )
            assert (
                plugin.last_chain[m.merge_key(event)]["messages"][-1]
                == "latest pair\n- [文件]"
            )
            provider = FakeProvider()
            plugin.context = FakeContext(provider)
            plugin.config["think_context"] = False
            await plugin._think(event, window.first_message, window, 0, 1)
            assert provider.calls[0]["image_urls"] == (
                window.all_images()[: m.THINK_IMAGE_LIMIT]
                if forward
                else ["leader-image"]
            )

    # A late image sorts before pictures already consumed by an earlier pass.
    provider = FakeProvider()
    plugin = m.SanSiErXingPlugin(FakeContext(provider), {"think_context": False})
    window = m.MergeWindow(1, 10, first_message="leader", leader_order=(5, 0, 0))
    window.donate((9, 0, 0), "later", ["late-a", "late-b"], [])
    await plugin._think(FakeEvent(), "leader", window, 0, 1)
    window.donate((2, 0, 0), "arrived out of order", ["early-a", "early-b"], [])
    await plugin._think(FakeEvent(), "leader", window, 0, 1)
    assert provider.calls[0]["image_urls"] == ["late-a", "late-b"]
    assert provider.calls[1]["image_urls"] == ["early-a", "early-b"]
    assert window.think_images_seen == {"late-a", "late-b", "early-a", "early-b"}
    print("whole-message image truncation and late-arrival ordering OK")


async def test_orphan_stale_move_order(m):
    """Move parked and stale bursts with image ownership exactly once.

    Args:
        m: Imported plugin module.
    """
    plugin = m.SanSiErXingPlugin(None, {"enable_thinking": False})
    event = FakeEvent(text="new leader", images=["new-image"], order=10)
    key = m.merge_key(event)
    orphan = m.MergeWindow(
        1,
        10,
        first_message="orphan leader",
        leader_order=(2, 0, 0),
        leader_images=["orphan-image"],
    )
    orphan.donate((1, 0, 0), "orphan before", ["orphan-before-image"], [])
    orphan.donate((3, 0, 0), "orphan after", ["orphan-after-image"], [])
    stale = m.MergeWindow(
        1,
        10,
        first_message="stale leader",
        leader_order=(5, 0, 0),
        leader_images=["stale-image"],
    )
    stale.donate((4, 0, 0), "stale before", ["stale-before-image"], [])
    stale.donate((6, 0, 0), "stale after", ["stale-after-image"], [])
    recent = m.MergeWindow(1, 10, first_message="recent parked")
    expired = m.MergeWindow(1, 10, first_message="expired parked")
    now = time.monotonic()
    plugin.orphaned[key] = [
        (now - m.ORPHAN_GRACE_SECONDS - 1, orphan),
        (now, recent),
        (now - m.ORPHAN_MAX_AGE_SECONDS - 1, expired),
    ]
    plugin.inflight[key] = (stale, now)
    plugin._random_quiet = lambda: 0
    await plugin.hold_window(event)
    new = event.get_extra("_reply_merge_window")
    assert [message.order[0] for message in new.earlier] == [1, 2, 3, 4, 5, 6]
    assert new.all_images() == [
        "orphan-before-image",
        "orphan-image",
        "orphan-after-image",
        "stale-before-image",
        "stale-image",
        "stale-after-image",
        "new-image",
    ]
    assert orphan.rescued and stale.rescued
    assert orphan.take_messages() == stale.take_messages() == []
    assert plugin.stale[key] == {stale}
    assert [old for _ts, old in plugin.orphaned[key]] == [recent, new]
    req = request("new leader", ["new-image"])
    await plugin.merge_tail(event, req)
    assert req.image_urls == new.all_images()
    assert "recent parked" not in req.prompt and "expired parked" not in req.prompt
    for old in (orphan, stale):
        old_event = FakeEvent()
        old_event.set_extra("_reply_merge_window", old)
        old_req = request("superseded")
        await plugin.merge_tail(old_event, old_req)
        assert old_event.is_stopped()
        assert old_req.prompt == "superseded"
    print("orphan and stale message/image moves OK")


async def test_terminate_drains_pipeline(m):
    """Drain actual host tasks through queueing, prompt merge and response.

    Args:
        m: Imported plugin module.
    """
    for runner in ("local", "third-party"):
        provider_started = asyncio.Event()
        provider_finished = asyncio.Event()
        finish_provider = asyncio.Event()
        waiting_done = asyncio.Event()
        allow_response = asyncio.Event()
        response_started = asyncio.Event()
        pipeline_done = asyncio.Event()
        session_gate = asyncio.Lock()
        await session_gate.acquire()

        async def complete(_index, _kwargs):
            provider_started.set()
            try:
                await finish_provider.wait()
            finally:
                provider_finished.set()
            return types.SimpleNamespace(completion_text="Ready <<reply>>")

        plugin = m.SanSiErXingPlugin(
            FakeContext(FakeProvider(complete), runner=runner),
            {
                "min_wait": 0.02,
                "max_wait": 0.03,
                "think_style": "Test voice",
                "think_context": False,
            },
        )
        event = FakeEvent(text="accepted leader", order=1)
        key = m.merge_key(event)
        req = request("accepted leader")
        resp = types.SimpleNamespace(completion_text="merged response")

        async def pipeline():
            if runner == "local":
                await plugin.hold_window(event)
                waiting_done.set()
                async with session_gate:
                    await plugin.merge_tail(event, req)
                    await plugin.finalize_request(event, req)
            else:
                await plugin.merge_tail(event, req)
                waiting_done.set()
                async with session_gate:
                    pass
            response_started.set()
            await allow_response.wait()
            await plugin.drop_stale_reply(event, resp)
            pipeline_done.set()

        leader = asyncio.create_task(pipeline())
        management = None
        try:
            await asyncio.wait_for(provider_started.wait(), 1)
            followup = FakeEvent(
                text="accepted followup", images=["followup-image"], order=2
            )
            await plugin.collect_followup(followup)
            assert followup.call_llm and not followup.is_stopped()
            window = plugin.pending[key]
            management = asyncio.create_task(plugin.terminate())
            await asyncio.sleep(0)
            assert plugin._closing
            late = FakeEvent(text="late must remain independent", order=3)
            await plugin.collect_followup(late)
            assert not late.is_stopped() and len(window.buffer) == 1
            assert not management.done()
            finish_provider.set()
            # Closing wakes the window, but must retain the host pipeline task.
            await asyncio.wait_for(waiting_done.wait(), 1)
            assert not management.done() and not pipeline_done.is_set()
            if runner == "local":
                assert event.get_extra("_reply_merge_window") is window
                assert key in plugin.orphaned
                assert req.prompt == "accepted leader"
            session_gate.release()
            await asyncio.wait_for(response_started.wait(), 1)
            assert "accepted followup" in req.prompt
            assert "late must remain independent" not in req.prompt
            assert req.image_urls == ["followup-image"]
            if runner == "local":
                assert plugin.inflight[key][0] is window
            else:
                assert key not in plugin.inflight
            assert not management.done()
            allow_response.set()
            await asyncio.wait_for(leader, 1)
            await asyncio.wait_for(management, 1)
            assert pipeline_done.is_set() and resp.completion_text == "merged response"
            assert not plugin.pending and not plugin.orphaned and not plugin.inflight
            assert not plugin.stale and not plugin.last_chain
            assert provider_finished.is_set()
        finally:
            if session_gate.locked():
                session_gate.release()
            allow_response.set()
            if not leader.done():
                leader.cancel()
            await asyncio.gather(leader, return_exceptions=True)
            if management is not None:
                await asyncio.gather(management, return_exceptions=True)
    print("management unload drains local and third-party pipelines OK")


async def test_leader_cancel_and_unload_guard(m):
    """Park cancelled leaders and reject unloads from them or their children.

    Args:
        m: Imported plugin module.
    """
    for stage in ("style", "model", "queue", "fallback"):
        entered = asyncio.Event()

        async def blocked(*_args, **_kwargs):
            entered.set()
            await asyncio.Event().wait()

        plugin = m.SanSiErXingPlugin(
            FakeContext(
                FakeProvider(blocked),
                runner="third-party" if stage == "fallback" else "local",
            ),
            {
                "min_wait": 0,
                "max_wait": 0.02,
                "think_style": "Test voice",
                "think_context": False,
            },
        )
        if stage == "style":
            plugin._style_context = blocked
        if stage == "queue":
            plugin._think_gate = asyncio.Semaphore(0)
        event = FakeEvent(text="cancelled leader", images=["leader-image"], order=1)
        key = m.merge_key(event)
        leader = asyncio.create_task(
            plugin.merge_tail(event, request())
            if stage == "fallback"
            else plugin.hold_window(event)
        )
        try:
            if stage == "queue":
                # Style resolution yields once before the real gate acquisition.
                for _ in range(20):
                    await asyncio.sleep(0.002)
                    if plugin._think_gate._waiters:
                        break
                assert plugin._think_gate._waiters
            else:
                await asyncio.wait_for(entered.wait(), 1)
            window = plugin.pending[key]
            followup = FakeEvent(
                text="cancelled followup", images=["followup-image"], order=2
            )
            await plugin.collect_followup(followup)
            leader.cancel()
            result = await asyncio.gather(leader, return_exceptions=True)
            assert isinstance(result[0], asyncio.CancelledError)
            assert event.is_stopped()
            assert key not in plugin.pending
            assert [old for _ts, old in plugin.orphaned[key]] == [window]
            assert window.first_message == "cancelled leader"
            assert window.buffer[0].lines == ["- cancelled followup"]
            assert window.all_images() == ["leader-image", "followup-image"]
            if stage != "queue":
                assert not plugin._think_gate.locked()
            else:
                plugin._think_gate.release()
                await asyncio.wait_for(plugin._think_gate.acquire(), 0.1)
                plugin._think_gate.release()
        finally:
            if not leader.done():
                leader.cancel()
            await asyncio.gather(leader, return_exceptions=True)

    for child in (False, True):
        plugin = m.SanSiErXingPlugin(None, {"enable_thinking": False})
        plugin._random_quiet = lambda: 0
        event = FakeEvent()

        async def self_unload():
            await plugin.hold_window(event)
            req = request()
            await plugin.merge_tail(event, req)
            await plugin.finalize_request(event, req)
            if child:
                await asyncio.create_task(plugin.terminate())
            else:
                await plugin.terminate()

        leader = asyncio.create_task(self_unload())
        result = await asyncio.gather(leader, return_exceptions=True)
        assert isinstance(result[0], asyncio.CancelledError), (child, result)
        assert not plugin._closing
        assert m.merge_key(event) in plugin.inflight
    print("leader cancellation parking and self/child unload guards OK")


async def test_cancel_management_request(m):
    """Keep accepted host tasks alive when the management request is cancelled.

    Args:
        m: Imported plugin module.
    """
    plugin = m.SanSiErXingPlugin(None, {"enable_thinking": False})
    plugin._random_quiet = lambda: 0
    queued = asyncio.Event()
    finish = asyncio.Event()
    event = FakeEvent(text="accepted before cancelled unload")
    req = request(event.get_message_str())

    async def pipeline():
        await plugin.hold_window(event)
        queued.set()
        await finish.wait()
        await plugin.merge_tail(event, req)
        await plugin.finalize_request(event, req)
        await plugin.drop_stale_reply(
            event, types.SimpleNamespace(completion_text="reply")
        )

    leader = asyncio.create_task(pipeline())
    management = None
    try:
        await asyncio.wait_for(queued.wait(), 1)
        management = asyncio.create_task(plugin.terminate())
        await asyncio.sleep(0)
        assert plugin._closing and not leader.done()
        management.cancel()
        result = await asyncio.gather(management, return_exceptions=True)
        assert isinstance(result[0], asyncio.CancelledError)
        assert not plugin._closing and not leader.done()
        assert plugin._debounce_enabled(FakeEvent())
        finish.set()
        await asyncio.wait_for(leader, 1)
        assert not event.is_stopped()
        assert req.prompt == "accepted before cancelled unload"
        assert not plugin.inflight
        await plugin.terminate()
    finally:
        finish.set()
        if not leader.done():
            leader.cancel()
        await asyncio.gather(leader, return_exceptions=True)
        if management is not None:
            await asyncio.gather(management, return_exceptions=True)
    print("cancelled management unload preserves the accepted pipeline OK")


async def test_unanswered_handoff(m):
    """Rescue unanswered input once across unload and reload on the same host.

    Args:
        m: Imported plugin module.
    """
    for failure in ("cancelled", "provider-selection", "request-hook", "reload"):
        context = FakeContext()
        plugin = m.SanSiErXingPlugin(context, {"enable_thinking": False})
        plugin._random_quiet = lambda: 0.02
        event = FakeEvent(
            text="unanswered leader", images=["old-leader-image"], order=5
        )
        key = m.merge_key(event)

        async def old_pipeline():
            await plugin.hold_window(event)
            if failure == "request-hook":
                await plugin.merge_tail(event, request("unanswered leader"))
                event.stop_event()
                return
            raise RuntimeError("Simulated host provider-selection failure")

        leader = asyncio.create_task(old_pipeline())
        await asyncio.sleep(0)
        assert key in plugin.pending
        for order, text, images in (
            (8, "old after", ["old-after-a", "old-after-b"]),
            (2, "old before", ["old-before-image"]),
        ):
            await plugin.collect_followup(
                FakeEvent(text=text, images=images, order=order)
            )
        if failure == "cancelled":
            leader.cancel()
        result = await asyncio.gather(leader, return_exceptions=True)
        if failure == "request-hook":
            assert event.is_stopped() and result == [None]
        else:
            assert isinstance(
                result[0],
                asyncio.CancelledError if failure == "cancelled" else RuntimeError,
            ), (failure, result)
        assert len(plugin.orphaned[key]) == 1
        now = time.monotonic()
        old = plugin.orphaned[key][0][1]
        old_closed_at = (
            now if failure == "provider-selection" else now - m.ORPHAN_GRACE_SECONDS - 1
        )
        expired = m.MergeWindow(1, 10, first_message="expired handoff")
        plugin.orphaned[key] = [
            (old_closed_at, old),
            (now - m.ORPHAN_MAX_AGE_SECONDS - 1, expired),
        ]
        await plugin.terminate()
        current_module = load_plugin() if failure == "reload" else m
        replacement = current_module.SanSiErXingPlugin(
            context, {"enable_thinking": False}
        )
        replacement._random_quiet = lambda: 0
        assert key in replacement.orphaned
        if failure == "provider-selection":
            assert (
                time.monotonic() - replacement.orphaned[key][0][0]
                >= m.ORPHAN_GRACE_SECONDS
            )
        else:
            assert replacement.orphaned[key][0][0] == old_closed_at
        assert not hasattr(context, "_reply_merge_handoff")
        assert not current_module.SanSiErXingPlugin(context, {}).orphaned

        async def new_pipeline(current_event, current_req):
            await replacement.hold_window(current_event)
            await replacement.merge_tail(current_event, current_req)
            await replacement.finalize_request(current_event, current_req)
            await replacement.drop_stale_reply(
                current_event, types.SimpleNamespace(completion_text="rescued response")
            )

        new_event = FakeEvent(text="new leader", images=["new-leader-image"], order=10)
        req = request("new leader", ["new-leader-image"])
        await asyncio.create_task(new_pipeline(new_event, req))
        for text in ("old before", "unanswered leader", "old after", "new leader"):
            assert text in req.prompt, (failure, req.prompt)
        assert "expired handoff" not in req.prompt
        assert (
            req.prompt.index("old before")
            < req.prompt.index("unanswered leader")
            < req.prompt.index("old after")
        )
        assert req.image_urls == [
            "old-before-image",
            "old-leader-image",
            "old-after-a",
            "old-after-b",
            "new-leader-image",
        ]
        next_event = FakeEvent(text="next independent", order=11)
        next_req = request("next independent")
        await asyncio.create_task(new_pipeline(next_event, next_req))
        assert next_req.prompt == "next independent"
        assert next_req.image_urls == []
        assert not replacement.orphaned
        await replacement.terminate()
    print("cancelled and failed host requests survive reload and rescue once OK")


async def run_async_regressions(m):
    """Run scheduling regressions with short, restored timing constants.

    Args:
        m: Imported plugin module.
    """
    settle, pause = m.THINK_SETTLE_SECONDS, m.THINK_REPLY_PAUSE
    group_quiet, group_window = m.GROUP_DECISION_QUIET, m.GROUP_DECISION_WINDOW
    m.THINK_SETTLE_SECONDS = 0.001
    m.THINK_REPLY_PAUSE = 0.001
    m.GROUP_DECISION_QUIET = 0.02
    m.GROUP_DECISION_WINDOW = 0.15
    try:
        await test_quality_review_and_group_decision(m)
        await test_group_reply_falls_back_to_current_chat(m)
        await test_group_interjection(m)
        await test_group_decision_batches_before_and_during_judgment(m)
        await test_explicit_wake_adopts_group_batch(m)
        await test_group_decision_reopens_quiet_verdict_and_recognizes_direct_turns(m)
        await test_group_context_and_reply_guidance(m)
        await test_group_broadcast_followup_and_name_call(m)
        await test_followup_during_quality_review(m)
        await test_fresh_history_boundary(m)
        await test_peer_event_and_request_interop(m)
        await test_decision_model_routes_text_and_keeps_image_thinking(m)
        await test_real_think_unseen(m)
        await test_hard_cap_budget(m)
        await test_history_cleanup(m)
        await test_image_message_ownership(m)
        # Host task context belongs to a pipeline and must not escape to later tests.
        for test in (
            test_orphan_stale_move_order,
            test_terminate_drains_pipeline,
            test_leader_cancel_and_unload_guard,
            test_cancel_management_request,
            test_unanswered_handoff,
        ):
            await asyncio.create_task(test(m))
    finally:
        m.THINK_SETTLE_SECONDS = settle
        m.THINK_REPLY_PAUSE = pause
        m.GROUP_DECISION_QUIET = group_quiet
        m.GROUP_DECISION_WINDOW = group_window


async def test_peer_event_and_request_interop(m):
    context = FakeContext()
    plugin = m.SanSiErXingPlugin(context, {})
    leader = FakeEvent(text="leader")
    key = m.merge_key(leader)
    window = m.MergeWindow(1, 10, first_message="leader")
    plugin.pending[key] = window

    for name, marker in (
        ("w1_event", {"is_user_message": False}),
        ("play_together_handled", True),
        ("provider_request", request("plugin prompt")),
        (
            "activated_handlers",
            [types.SimpleNamespace(event_filters=[type("RegexFilter", (), {})()])],
        ),
    ):
        peer = FakeEvent()
        peer.set_extra(name, marker)
        await plugin.collect_followup(peer)
        await plugin.hold_window(peer)
        assert not peer.call_llm and not peer.is_stopped() and not window.buffer
        assert peer.get_extra("_reply_merge_window") is None

    already_claimed = FakeEvent()
    already_claimed.should_call_llm(True)
    await plugin.collect_followup(already_claimed)
    assert not window.buffer
    followup = FakeEvent(text="sticker context", images=["sticker.png"])
    await plugin.collect_followup(followup)
    assert followup.call_llm and not followup.is_stopped()
    leader.set_extra("_reply_merge_window", window)
    req = request("leader")
    await plugin.merge_tail(leader, req)
    assert "sticker context" in req.prompt and req.image_urls == ["sticker.png"]

    # The final tool list can be supplied by a request hook after merge_tail.
    req.func_tool = ["w1_delegate_to_codex"]
    await plugin.finalize_request(leader, req)
    assert key not in plugin.inflight
    req.func_tool = None
    leader.set_extra("enable_streaming", True)
    await plugin.finalize_request(leader, req)
    assert key not in plugin.inflight
    leader.set_extra("enable_streaming", False)
    leader.set_extra("action_type", "live")
    await plugin.finalize_request(leader, req)
    assert key not in plugin.inflight
    leader.set_extra("action_type", None)
    await plugin.finalize_request(leader, req)
    assert plugin.inflight[key][0] is window
    await plugin.terminate()
    print("peer event routing, merged images and protected replies OK")


async def test_fresh_history_boundary(m):
    plugin = m.SanSiErXingPlugin(FakeContext(), {})
    event = FakeEvent(umo="test:FriendMessage:alice", private=True)
    history = [{"role": "user", "content": "旧问题"}, {"role": "assistant", "content": "追问"}]
    now = time.time()
    moment = {"last_user": now - 40000, "last_reply": now - 39900}
    clocks = types.SimpleNamespace(sessions={event.unified_msg_origin: moment}, boundary=lambda *_: 2)
    peer = types.SimpleNamespace(config={}, closing=False, clocks=clocks, number=lambda *_: 6)
    plugin.context.get_registered_star = lambda _: types.SimpleNamespace(activated=True, star_cls=peer)
    assert plugin._fresh_history(event, types.SimpleNamespace(), history) == []
    assert moment["last_user"] == now - 40000  # A draft cannot reset the clock.
    moment["last_reply"] = now - 1
    fresh = history + [{"role": "user", "content": "今天想说的"}]
    assert plugin._fresh_history(event, types.SimpleNamespace(), fresh) == fresh[2:]
    plugin.context.get_registered_star = lambda _: None
    assert plugin._fresh_history(event, types.SimpleNamespace(updated_at=now - 40000), history) == []
    marked = "今天\n[reply_merge:thought:1234abcd]\n旧催问\n[/reply_merge:thought:1234abcd]"
    original = [{"role": "user", "content": marked}]
    assert m.without_saved_drafts(original) == [{"role": "user", "content": "今天"}]
    assert original[0]["content"] == marked
    await plugin.terminate()
    print("fresh history boundary, standalone fallback and saved draft cleanup OK")


def test_model_option_compatibility(m):
    class Config(dict):
        pass

    config = Config(decision_provider_id="missing-model", group_decision_provider_id="decision-b")
    config.schema = {"decision_provider_id": {}, "group_decision_provider_id": {}}
    providers = [
        {"id": "decision-a", "enable": True, "provider_type": "decision", "model": "Model A"},
        {"id": "decision-b", "enable": True, "provider_type": "decision", "model": "Model B"},
        {"id": "disabled", "enable": False, "provider_type": "decision"},
        {"id": "chat", "enable": True, "provider_type": "chat_completion"},
    ]
    manager = types.SimpleNamespace(
        providers_config=providers,
        get_merged_provider_config=lambda config: {"provider_source_id": "shared-source", **config},
    )
    m.add_decision_model_options(types.SimpleNamespace(provider_manager=manager), config, config.schema)
    decision = config.schema["decision_provider_id"]
    assert decision["options"] == ["", "decision-a", "decision-b", "missing-model"]
    assert decision["labels"][1] == "Model A（shared-source / decision-a）"
    assert config.schema["group_decision_provider_id"]["options"] == ["", "decision-a", "decision-b"]
    assert config["decision_provider_id"] == "missing-model"


def main() -> None:
    install_stubs()
    m = load_plugin()
    test_model_option_compatibility(m)
    test_window_grouping(m)
    test_verdict_parsing(m)
    test_scope_gate(m)
    test_stale_reply_discard(m)
    test_stale_content_rides(m)
    test_lazy_loop(m)
    asyncio.run(run_async_regressions(m))
    print("ALL LOGIC TESTS PASSED")


if __name__ == "__main__":
    main()
