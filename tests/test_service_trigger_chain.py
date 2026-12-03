"""ticket 08：触发器行为表、preprocessor、Service 命令包装、通知/启动。

用 06 的合成 CQEvent 直接驱动 :class:`hoshino.msghandler.MessageDispatcher`，
不启动 nb2、不联网。每个用例前清空全局注册表，避免 Service/trigger 串味。
"""

import asyncio
import functools

import pytest

import hoshino
from hoshino import config, msghandler, service, trigger
from hoshino.compat import permission as perm
from hoshino.compat.event import CQEvent
from hoshino.compat.exception import FinishedException
from hoshino.compat.message import Message, MessageSegment
from hoshino.compat.session import CommandSession

GROUP_ID = 800001
USER_ID = 700002
SELF_ID = 4011264549


def async_test(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return asyncio.run(func(*args, **kwargs))

    return wrapper


_current_id = [0]


def make_event(message='', *, to_me=False, role='member', user_id=USER_ID,
               message_type='group', group_id=GROUP_ID):
    _current_id[0] += 1
    i = _current_id[0]
    data = {
        'post_type': 'message',
        'time': 1_700_000_000,
        'self_id': SELF_ID,
        'message_type': message_type,
        'sub_type': 'normal' if message_type == 'group' else 'friend',
        'user_id': user_id,
        'message_id': i,
        'raw_message_id': f'ROBOT1.0_test-{i}',
        'message': Message(message),
        'raw_message': str(message),
        'to_me': to_me,
        'sender': {'user_id': user_id, 'nickname': '测试员'},
    }
    if role is not None:
        data['sender']['role'] = role
    if message_type == 'group':
        data['group_id'] = group_id
    return CQEvent(data)


class FakeBot:
    def __init__(self):
        self.sent = []
        self.remembered = []

    def remember_event(self, event):
        self.remembered.append(event)

    async def send(self, event, message, at_sender=False, **kwargs):
        self.sent.append((str(message), at_sender, kwargs))


@pytest.fixture(autouse=True)
def clean_registries(monkeypatch):
    trigger.clear()
    service._commands.clear()
    service._message_handlers.clear()
    service._notice_handlers.clear()
    service._request_handlers.clear()
    service._preprocessors.clear()
    service._startup_funcs.clear()
    service._loaded_services.clear()
    msghandler.reset()
    monkeypatch.setattr(config, 'SUPERUSERS', set())
    yield
    trigger.clear()
    service._loaded_services.clear()


@pytest.fixture
def bot():
    return FakeBot()


@pytest.fixture
def dispatcher(bot):
    return msghandler.MessageDispatcher(bot=bot)


# --------------------------------------------------------------- 触发器表


@async_test
async def test_prefix_strips_word_and_records_prefix(bot, dispatcher):
    sv = service.Service('prefix-test')
    seen = []

    @sv.on_prefix('查卡')
    async def handler(inner_bot, event):
        seen.append((inner_bot is bot, event['prefix'],
                     event.message.extract_plain_text()))

    assert await dispatcher.dispatch(bot, make_event('查卡 123')) is True
    assert seen == [(True, '查卡', '123')]


@async_test
async def test_fullmatch_requires_single_text_segment(bot, dispatcher):
    sv = service.Service('fullmatch-test')
    seen = []

    @sv.on_fullmatch('查卡')
    async def handler(inner_bot, event):
        seen.append('full')

    await dispatcher.dispatch(bot, make_event('查卡'))
    await dispatcher.dispatch(bot, make_event('查卡 123'))
    assert seen == ['full']


@async_test
async def test_fullmatch_switch_continues_to_next_trigger(bot, dispatcher):
    sv_full = service.Service('fullmatch-switch')
    sv_prefix = service.Service('prefix-after-switch')
    seen = []

    @sv_full.on_fullmatch('查卡')
    async def full(inner_bot, event):
        seen.append('full')

    @sv_prefix.on_prefix('查卡')
    async def prefix(inner_bot, event):
        seen.append('prefix')

    await dispatcher.dispatch(bot, make_event('查卡 123'))
    assert seen == ['prefix']


@async_test
async def test_only_to_me_requires_mention_or_private(bot, dispatcher):
    sv = service.Service('only-to-me')
    seen = []

    @sv.on_prefix('查卡', only_to_me=True)
    async def handler(inner_bot, event):
        seen.append(event['to_me'])

    await dispatcher.dispatch(bot, make_event('查卡', to_me=False))
    assert seen == []
    await dispatcher.dispatch(bot, make_event('查卡', to_me=True))
    assert seen == [True]


@async_test
async def test_suffix_and_keyword_triggers(bot, dispatcher):
    sv = service.Service('suffix-keyword')
    seen = []

    @sv.on_suffix('是谁')
    async def suffix(inner_bot, event):
        seen.append(('suffix', event['suffix']))

    @sv.on_keyword('测试词')
    async def keyword(inner_bot, event):
        seen.append(('keyword', event.plain_text))

    await dispatcher.dispatch(bot, make_event('这只猫是谁'))
    await dispatcher.dispatch(bot, make_event('包含测试词的消息'))
    assert seen[0] == ('suffix', '是谁')
    assert seen[1] == ('keyword', '包含测试词的消息')


@async_test
async def test_first_matching_handler_blocks_the_rest(bot, dispatcher):
    first = service.Service('block-first')
    second = service.Service('block-second')
    seen = []

    @first.on_prefix('帮助')
    async def handler_one(inner_bot, event):
        seen.append('first')

    @second.on_prefix('帮助')
    async def handler_two(inner_bot, event):
        seen.append('second')

    await dispatcher.dispatch(bot, make_event('帮助'))
    assert seen == ['first']


@async_test
async def test_on_message_runs_for_every_message_without_blocking(bot, dispatcher):
    sv = service.Service('on-message')
    counts = []

    @sv.on_message()
    async def watcher(inner_bot, event):
        counts.append(event.message.extract_plain_text())

    @sv.on_prefix('命令')
    async def command(inner_bot, event):
        counts.append('prefix')

    await dispatcher.dispatch(bot, make_event('普通消息'))
    await dispatcher.dispatch(bot, make_event('命令 参数'))
    assert counts == ['普通消息', '命令 参数', 'prefix']


# --------------------------------------------------------- 对别人说的消息


@async_test
async def test_message_mentioning_someone_else_is_not_handled(bot, dispatcher):
    """全量模式下别人 @ 另一个 bot 的消息也会推给本 bot，它不是在跟本 bot 说话。

    at 段不计入纯文本，rex/keyword 不拦就会把消息里的命令当成对本 bot 说的
    （2026-12-03 群里 @ 另一个 bot 的「详细查询」被本 bot 抢答）。
    """
    sv = service.Service('addressed-elsewhere')
    seen = []

    @sv.on_rex(r'^详细查询(图|文字)? ?(\d{13})?$')
    async def detail(inner_bot, event):
        seen.append(('rex', event.message.extract_plain_text()))

    @sv.on_keyword('详细查询')
    async def keyword(inner_bot, event):
        seen.append(('keyword', event.plain_text))

    await dispatcher.dispatch(
        bot, make_event('[CQ:at,qq=700002] 详细查询 1423539397179'))
    assert seen == []


@async_test
async def test_mention_appended_at_tail_is_not_handled(bot, dispatcher):
    """AT 事件里 adapter 会把别人的 mention 追加到消息末尾，同样要拦。"""
    sv = service.Service('addressed-elsewhere-tail')
    seen = []

    @sv.on_rex(r'^详细查询(图|文字)? ?(\d{13})?$')
    async def detail(inner_bot, event):
        seen.append('rex')

    await dispatcher.dispatch(
        bot, make_event('详细查询 1423539397179[CQ:at,qq=700002]'))
    assert seen == []


@async_test
async def test_bare_and_mentioned_messages_still_handled(bot, dispatcher):
    """没 @ 任何人（裸命令）或 @ 了本 bot 时，触发链不变。"""
    sv = service.Service('addressed-to-me')
    seen = []

    @sv.on_rex(r'^详细查询(图|文字)? ?(\d{13})?$')
    async def detail(inner_bot, event):
        seen.append(event['to_me'])

    await dispatcher.dispatch(bot, make_event('详细查询 1423539397179'))
    await dispatcher.dispatch(
        bot, make_event('详细查询 1423539397179', to_me=True))
    assert seen == [False, True]


@async_test
async def test_addressed_elsewhere_still_runs_preprocessors(bot, dispatcher):
    """preprocessor（kanna 的成员记录等）照常跑，只拦后面的响应链。"""
    calls = []

    @service.message_preprocessor
    async def spy(inner_bot, event, _plugin_manager):
        calls.append('preprocessor')

    sv = service.Service('addressed-elsewhere-preprocessor')

    @sv.on_message()
    async def watcher(inner_bot, event):
        calls.append('on_message')

    @sv.on_rex(r'^详细查询(图|文字)? ?(\d{13})?$')
    async def detail(inner_bot, event):
        calls.append('rex')

    await dispatcher.dispatch(
        bot, make_event('[CQ:at,qq=700002] 详细查询 1423539397179'))
    assert calls == ['preprocessor']


@async_test
async def test_at_everyone_is_not_addressed_elsewhere(bot, dispatcher):
    """`@全体成员` 是广播，不是“@ 了别人”；仍按裸命令语义触发。"""
    sv = service.Service('at-everyone')
    seen = []

    @sv.on_rex(r'^详细查询(图|文字)? ?(\d{13})?$')
    async def detail(inner_bot, event):
        seen.append(event['to_me'])

    await dispatcher.dispatch(
        bot, make_event('[CQ:at,qq=all] 详细查询 1423539397179'))
    assert seen == [False]


# ------------------------------------------------------------- preprocessor


@async_test
async def test_preprocessor_runs_in_registration_order(bot, dispatcher):
    order = []

    @service.message_preprocessor
    async def first(inner_bot, event, _plugin_manager):
        order.append(('first', inner_bot is bot))

    @service.message_preprocessor
    async def second(inner_bot, event):
        order.append(('second', inner_bot is bot))

    sv = service.Service('preprocessor-order')

    @sv.on_prefix('查卡')
    async def handler(inner_bot, event):
        order.append('handler')

    await dispatcher.dispatch(bot, make_event('查卡'))
    assert order == [('first', True), ('second', True), 'handler']


@async_test
async def test_preprocessor_truthy_aborts_whole_message(bot, dispatcher):
    sv = service.Service('preprocessor-abort')
    order = []

    @service.message_preprocessor
    async def blocker(inner_bot, event, _plugin_manager):
        order.append('blocker')
        return 'spam'

    @service.message_preprocessor
    async def never(inner_bot, event, _plugin_manager):
        order.append('never')

    @sv.on_prefix('查卡')
    async def handler(inner_bot, event):
        order.append('handler')

    assert await dispatcher.dispatch(bot, make_event('查卡')) is True
    assert order == ['blocker']


@async_test
async def test_preprocessor_not_run_twice_for_duplicate_event(bot, dispatcher):
    calls = []

    @service.message_preprocessor
    async def counter(inner_bot, event, _plugin_manager):
        calls.append(1)

    event = make_event('任意')
    await dispatcher.dispatch(bot, event)
    await dispatcher.dispatch(bot, event)
    assert calls == [1]


# ----------------------------------------------------------- Service 命令


@async_test
async def test_service_command_gets_session_with_argv_and_state(bot, dispatcher):
    sv = service.Service('command-wrap')
    seen = []

    @sv.on_command('测试命令', aliases=('测试',), only_to_me=False)
    async def handler(session: CommandSession):
        seen.append((
            session.ctx['group_id'],
            session.argv,
            session.current_arg_text,
            isinstance(session.state, dict),
        ))
        session.state['called'] = True
        await session.send('ok')

    await dispatcher.dispatch(bot, make_event('/测试命令 a "b c"'))
    assert seen == [(GROUP_ID, ['a', 'b c'], 'a "b c"', True)]
    assert bot.sent == [('ok', False, {})]


@async_test
async def test_service_command_finish_stops_handler_and_sends(bot, dispatcher):
    sv = service.Service('command-finish')
    after = []

    @sv.on_command('结束', only_to_me=False)
    async def handler(session):
        session.finish('done', at_sender=True)
        after.append('unreachable')

    assert await dispatcher.dispatch(bot, make_event('/结束')) is True
    assert after == []
    assert bot.sent == [('done', True, {})]


@async_test
async def test_service_command_alias_and_permission(bot, dispatcher):
    sv = service.Service('command-perm')
    seen = []

    @sv.on_command('管理命令', aliases=('管理',), permission=perm.GROUP_ADMIN,
                    only_to_me=False)
    async def handler(session):
        seen.append('called')

    await dispatcher.dispatch(bot, make_event('/管理命令', role='member'))
    assert seen == []
    await dispatcher.dispatch(bot, make_event('/管理', role='admin'))
    assert seen == ['called']


@async_test
async def test_disabled_service_command_is_not_called(bot, dispatcher):
    sv = service.Service('command-disabled', enable_on_default=False)
    seen = []

    @sv.on_command('禁用服务', only_to_me=False)
    async def handler(session):
        seen.append('called')

    await dispatcher.dispatch(bot, make_event('/禁用服务'))
    assert seen == []


@async_test
async def test_sucmd_only_for_superuser_and_private(monkeypatch, bot, dispatcher):
    monkeypatch.setattr(config, 'SUPERUSERS', {USER_ID})
    seen = []

    @service.sucmd('超级命令')
    async def handler(session):
        seen.append(session.ctx['user_id'])

    # 群聊 + force_private=True：只提示，不执行
    await dispatcher.dispatch(bot, make_event('/超级命令'))
    assert seen == []
    assert bot.sent and 'private session' in bot.sent[0][0]

    # 私聊：C2C 事件
    private = make_event('/超级命令', message_type='private', role=None)
    await dispatcher.dispatch(bot, private)
    assert seen == [USER_ID]


# ------------------------------------------------------------- 通知/启动


@async_test
async def test_service_notice_handler(bot):
    sv = service.Service('notice-test')
    seen = []

    @sv.on_notice('group_decrease.kick_me')
    async def on_kick(session):
        seen.append((session.event.group_id, session.event.operator_id))

    event = CQEvent({
        'post_type': 'notice',
        'notice_type': 'group_decrease',
        'sub_type': 'kick_me',
        'group_id': GROUP_ID,
        'user_id': USER_ID,
        'operator_id': USER_ID,
    })
    await msghandler.dispatch_notice(bot, event)
    assert seen == [(GROUP_ID, USER_ID)]


@async_test
async def test_startup_registration_order():
    order = []

    @service.on_startup
    async def first():
        order.append('first')

    sv = service.Service('startup-test')

    @sv.on_startup
    async def second():
        order.append('second')

    await service.run_startups()
    assert order == ['first', 'second']


@async_test
async def test_remember_event_is_called_before_handlers(bot, dispatcher):
    sv = service.Service('remember-event')
    seen = []

    @sv.on_prefix('查卡')
    async def handler(inner_bot, event):
        seen.append(len(bot.remembered))

    await dispatcher.dispatch(bot, make_event('查卡'))
    assert seen == [1]
    assert bot.remembered[0].message_id > 0


@async_test
async def test_no_handler_returns_false(bot, dispatcher):
    assert await dispatcher.dispatch(bot, make_event('没有触发器')) is False
