"""ticket 06：adapter-qq 事件 → OneBot v11 形状的 CQEvent。

测试用合成 openid（全 32 位 hex，但不是真实数据），形状照抄 spike 01 的
payload；openid 只允许出现在事件内部，出门必须已经是 vuin。
"""

import logging

import pytest

from nonebot.adapters.qq.event import (
    C2CMessageCreateEvent,
    GroupAddRobotEvent,
    GroupAtMessageCreateEvent,
    GroupMessageCreateEvent,
)

from hoshino.compat.event import CQEvent, EventDeduper, MessageIdMap, from_adapter_event

BOT_OPENID = 'AAAABBBBCCCCDDDDEEEEFFFF00001111'
USER_OPENID = '11112222333344445555666677778888'
GROUP_OPENID = '99990000AAAABBBBCCCCDDDDEEEEFFFF'
OTHER_OPENID = '0000AAAA1111BBBB2222CCCC3333DDDD'

USER_VUIN = 700001
OTHER_VUIN = 700002
GROUP_VUIN = 800001
SELF_ID = 4011264549
MESSAGE_ID = 'ROBOT1.0_synthetic-message-id'

IMAGE_URL = 'https://example.invalid/download?fileid=synthetic&rkey=synthetic'


class FakeResolver:
    """小规模、确定性的身份映射；未登记的 openid 直接报错。"""

    def __init__(self):
        self.users = {USER_OPENID: USER_VUIN, OTHER_OPENID: OTHER_VUIN}
        self.groups = {GROUP_OPENID: GROUP_VUIN}
        self.calls = []

    def openid_to_vuin(self, openid, *, create=True):
        self.calls.append(('user', openid, create))
        return self.users[openid]

    def group_openid_to_vuin(self, group_openid, *, create=True):
        self.calls.append(('group', group_openid, create))
        return self.groups[group_openid]


def make_mentions(*openids, is_you=()):
    return [
        {
            'bot': openid in (BOT_OPENID,) or openid in is_you,
            'id': openid,
            'is_you': openid in is_you,
            'member_nickname': '合成昵称',
            'member_openid': openid,
            'member_role': 'member',
            'scope': 'single',
            'username': '合成昵称',
        }
        for openid in openids
    ]


def make_group_payload(content, *, mentions=None, attachments=None,
                       message_id=MESSAGE_ID, role='owner'):
    payload = {
        'author': {
            'id': USER_OPENID,
            'bot': False,
            'member_nickname': '测试员',
            'member_openid': USER_OPENID,
            'member_role': role,
            'union_openid': '',
            'username': '测试员',
        },
        'content': content,
        'group_id': GROUP_OPENID,
        'group_openid': GROUP_OPENID,
        'id': message_id,
        'message_scene': {'ext': [], 'source': 'default'},
        'message_type': 0,
        'timestamp': '2026-12-01T16:52:16+08:00',
    }
    if mentions is not None:
        payload['mentions'] = mentions
    if attachments is not None:
        payload['attachments'] = attachments
    return payload


def make_group_event(cls=GroupMessageCreateEvent, **kwargs):
    return cls.model_validate(make_group_payload(**kwargs))


@pytest.fixture
def resolver():
    return FakeResolver()


@pytest.fixture
def deduper():
    return EventDeduper()


@pytest.fixture
def message_ids():
    return MessageIdMap()


def adapt(event, *, resolver, deduper, message_ids, self_id=SELF_ID):
    return from_adapter_event(
        event,
        resolver=resolver,
        deduper=deduper,
        message_ids=message_ids,
        self_id=self_id,
    )


def test_group_at_message_normalizes_to_onebot_shape(caplog, resolver, deduper,
                                                    message_ids):
    caplog.set_level(logging.INFO, logger='hoshino.compat.event')
    event = make_group_event(
        content=f'<@{BOT_OPENID}> 查卡',
        mentions=make_mentions(BOT_OPENID, is_you=(BOT_OPENID,)),
    )

    ev = adapt(event, resolver=resolver, deduper=deduper,
               message_ids=message_ids)

    assert isinstance(ev, CQEvent)
    assert ev['post_type'] == 'message'
    assert ev['message_type'] == 'group'
    assert ev['sub_type'] == 'normal'

    # 出门的身份必须全是 int vuin。
    assert ev['user_id'] == USER_VUIN
    assert ev['group_id'] == GROUP_VUIN
    assert isinstance(ev['user_id'], int)
    assert isinstance(ev['group_id'], int)
    assert ev['self_id'] == SELF_ID

    # message_id 是进程内 int，原始字符串可从 raw_message_id 取回。
    assert isinstance(ev['message_id'], int)
    assert ev.raw_message_id == MESSAGE_ID

    # 归一化：self mention 剥掉、text lstrip、空 text 段删除。
    assert [seg.type for seg in ev.message] == ['text']
    assert ev.message[0].data['text'] == '查卡'
    assert ev.message.extract_plain_text() == '查卡'
    assert str(ev.message) == '查卡'
    assert ev['raw_message'] == '查卡'
    assert ev['to_me'] is True

    # sender 是 nb1 形状的 dict，role 来自 member_role。
    assert ev.sender['user_id'] == USER_VUIN
    assert ev.sender['nickname'] == '测试员'
    assert ev.sender['role'] == 'owner'
    assert ev.sender.get('role') == 'owner'

    # 日志必须能直接追到 openid → vuin。
    assert USER_OPENID in caplog.text
    assert GROUP_OPENID in caplog.text
    assert str(USER_VUIN) in caplog.text
    assert str(GROUP_VUIN) in caplog.text
    assert '→' in caplog.text


def test_empty_text_after_self_mention_is_deleted(resolver, deduper, message_ids):
    # spike 03 的向量：`<@BOT> <face...>` + 图 → 剥 mention、lstrip 后剩下空 text。
    # 空 text 段必须删除，否则 on_fullmatch 的 len(message)==1 判断失效。
    event = make_group_event(
        content=f'<@{BOT_OPENID}> <faceType=6,faceId="0",ext="eyJ0ZXh0IjoiIn0=">',
        mentions=make_mentions(BOT_OPENID, is_you=(BOT_OPENID,)),
        attachments=[{
            'content_type': 'image/jpeg',
            'filename': 'synthetic.jpg',
            'height': 1,
            'size': 1,
            'url': IMAGE_URL,
            'width': 1,
        }],
    )

    ev = adapt(event, resolver=resolver, deduper=deduper,
               message_ids=message_ids)

    assert [seg.type for seg in ev.message] == ['image']
    assert ev.message[0].data['file'] == IMAGE_URL
    assert ev['to_me'] is True


def test_full_message_to_me_is_recomputed_from_mentions(resolver, deduper,
                                                        message_ids):
    event = make_group_event(
        content=f'<@{BOT_OPENID}> 查卡',
        mentions=make_mentions(BOT_OPENID, is_you=(BOT_OPENID,)),
    )
    # adapter 对全量消息给的是 False，只有 mentions[].is_you 知道真相。
    assert event.to_me is False

    ev = adapt(event, resolver=resolver, deduper=deduper,
               message_ids=message_ids)

    assert ev['to_me'] is True


def test_plain_full_message_is_not_to_me(resolver, deduper, message_ids):
    event = make_group_event(content='查卡')

    ev = adapt(event, resolver=resolver, deduper=deduper,
               message_ids=message_ids)

    assert ev['to_me'] is False
    assert ev.message.extract_plain_text() == '查卡'


def test_at_event_without_mentions_falls_back_to_adapter_to_me(
        resolver, deduper, message_ids):
    # AT 事件可能没有 mentions；adapter 声明 to_me=True，必须信任它。
    event = make_group_event(
        cls=GroupAtMessageCreateEvent,
        content=f'<@{BOT_OPENID}> 查卡',
    )

    ev = adapt(event, resolver=resolver, deduper=deduper,
               message_ids=message_ids)

    assert ev['to_me'] is True
    assert [seg.type for seg in ev.message] == ['text']
    assert ev.message[0].data['text'] == '查卡'


def test_mentioning_someone_else_is_not_to_me(resolver, deduper, message_ids):
    event = make_group_event(
        content=f'<@{OTHER_OPENID}> 查卡',
        mentions=make_mentions(OTHER_OPENID),
    )

    ev = adapt(event, resolver=resolver, deduper=deduper,
               message_ids=message_ids)

    assert ev['to_me'] is False
    assert ev.message[0].type == 'at'
    assert ev.message[0].data['qq'] == str(OTHER_VUIN)
    assert ev.message[1].type == 'text'
    assert ev.message[1].data['text'] == ' 查卡'


def test_at_everyone_is_not_to_me_and_does_not_crash(resolver, deduper,
                                                    message_ids):
    # `@全体成员` 是 GroupMentionEveryone：没有 id、is_you 恒为 True。
    # 它既不能进 self mention 集合（取 id 会 AttributeError），也不能把
    # to_me 置 true——与 nb1 的 is_tome() 一致（只有 @ 本 bot 才算）。
    event = make_group_event(
        content='<@all> 查卡',
        mentions=[{'scope': 'all', 'is_you': True, 'username': '全体成员'}],
    )

    ev = adapt(event, resolver=resolver, deduper=deduper,
               message_ids=message_ids)

    assert ev['to_me'] is False
    assert [seg.type for seg in ev.message] == ['at', 'text']
    assert ev.message[0].data['qq'] == 'all'
    assert ev.message[1].data['text'] == ' 查卡'


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_same_raw_message_id_produces_only_one_event(resolver):
    deduper = EventDeduper(clock=FakeClock())
    message_ids = MessageIdMap()
    kwargs = dict(content='查卡', message_id='ROBOT1.0_duplicated')

    first = adapt(make_group_event(**kwargs), resolver=resolver,
                  deduper=deduper, message_ids=message_ids)
    second = adapt(make_group_event(**kwargs), resolver=resolver,
                   deduper=deduper, message_ids=message_ids)

    assert first is not None
    assert second is None


def test_duplicate_at_event_is_logged(resolver, caplog):
    caplog.set_level(logging.INFO, logger='hoshino.compat.event')
    deduper = EventDeduper(clock=FakeClock())
    message_ids = MessageIdMap()
    message_id = 'ROBOT1.0_at-duplicated'

    full = make_group_event(content='查卡', message_id=message_id)
    at = make_group_event(cls=GroupAtMessageCreateEvent, content='查卡',
                          message_id=message_id)

    assert adapt(full, resolver=resolver, deduper=deduper,
                 message_ids=message_ids) is not None
    assert adapt(at, resolver=resolver, deduper=deduper,
                 message_ids=message_ids) is None

    assert message_id in caplog.text
    assert 'duplicate AT event dropped' in caplog.text


def test_dedup_window_expires_after_120_seconds(resolver):
    clock = FakeClock()
    deduper = EventDeduper(ttl=120, clock=clock)
    message_ids = MessageIdMap()
    kwargs = dict(content='查卡', message_id='ROBOT1.0_ttl')

    assert adapt(make_group_event(**kwargs), resolver=resolver,
                 deduper=deduper, message_ids=message_ids) is not None

    clock.now = 119
    assert adapt(make_group_event(**kwargs), resolver=resolver,
                 deduper=deduper, message_ids=message_ids) is None

    clock.now = 120
    assert adapt(make_group_event(**kwargs), resolver=resolver,
                 deduper=deduper, message_ids=message_ids) is not None


def test_message_id_map_is_stable_reversible_and_expires():
    clock = FakeClock()
    ids = MessageIdMap(ttl=360, clock=clock)

    message_id = ids.to_int('ROBOT1.0_reversible')

    assert isinstance(message_id, int)
    assert ids.to_int('ROBOT1.0_reversible') == message_id
    assert ids.to_int('ROBOT1.0_another') != message_id
    assert ids.to_raw(message_id) == 'ROBOT1.0_reversible'

    clock.now = 359
    assert ids.to_raw(message_id) == 'ROBOT1.0_reversible'

    clock.now = 360
    assert ids.to_raw(message_id) is None


def make_c2c_event(content='你好', message_id='ROBOT1.0_synthetic-c2c'):
    return C2CMessageCreateEvent.model_validate({
        'author': {
            'id': USER_OPENID,
            'user_openid': USER_OPENID,
            'union_openid': '',
            'username': '测试员',
        },
        'content': content,
        'id': message_id,
        'message_scene': {'ext': [], 'source': 'default'},
        'message_type': 0,
        'timestamp': '2026-12-01T16:53:09+08:00',
    })


def test_c2c_message_becomes_private_onebot_event(resolver, deduper,
                                                 message_ids):
    ev = adapt(make_c2c_event(), resolver=resolver, deduper=deduper,
               message_ids=message_ids)

    assert ev['post_type'] == 'message'
    assert ev['message_type'] == 'private'
    assert ev['sub_type'] == 'friend'
    assert ev['user_id'] == USER_VUIN
    assert ev.group_id is None
    assert ev['to_me'] is True
    assert ev.message.extract_plain_text() == '你好'
    assert ev.sender['user_id'] == USER_VUIN
    assert ev.sender['nickname'] == '测试员'


def test_group_add_robot_becomes_notice_event(resolver, deduper, message_ids):
    event = GroupAddRobotEvent.model_validate({
        'timestamp': '2026-12-01T16:52:16+08:00',
        'group_openid': GROUP_OPENID,
        'op_member_openid': USER_OPENID,
        'event_id': 'GROUP_ADD_ROBOT:synthetic',
    })

    ev = adapt(event, resolver=resolver, deduper=deduper,
               message_ids=message_ids)

    assert ev['post_type'] == 'notice'
    assert ev['notice_type'] == 'group_increase'
    assert ev['sub_type'] == 'invite'
    assert ev['group_id'] == GROUP_VUIN
    assert ev['user_id'] == USER_VUIN
    assert ev['operator_id'] == USER_VUIN
    assert ev.message is None


@pytest.fixture(autouse=True)
def reset_global_resolver():
    from hoshino.compat import identity

    identity.set_identity_resolver(None)
    yield
    identity.set_identity_resolver(None)


def test_event_surfaces_default_resolver_failure(tmp_path, monkeypatch,
                                                deduper, message_ids):
    blocker = tmp_path / 'blocker'
    blocker.write_text('not a directory', encoding='utf-8')
    monkeypatch.setenv('HOSHINO_IDMAP_DB', str(blocker / 'idmap.sqlite3'))
    event = make_group_event(content='查卡')

    with pytest.raises(RuntimeError, match='HOSHINO_IDMAP_DB'):
        from_adapter_event(event, deduper=deduper, message_ids=message_ids,
                           self_id=SELF_ID)


def test_event_uses_default_identity_store_resolver(tmp_path, monkeypatch,
                                                    deduper, message_ids):
    from hoshino.identity import IdentityStore, derive_vuin

    db_path = tmp_path / 'identity.sqlite3'
    # 模拟已导入的 idmap：解析器要求库已存在，不会自动建空库。
    IdentityStore(db_path).close()
    monkeypatch.setenv('HOSHINO_IDMAP_DB', str(db_path))
    event = make_group_event(content='查卡')

    ev = from_adapter_event(event, deduper=deduper, message_ids=message_ids,
                            self_id=SELF_ID)

    assert ev['user_id'] == derive_vuin(USER_OPENID)
    assert ev['group_id'] == derive_vuin(GROUP_OPENID)


def test_global_injected_resolver_is_used_by_default(deduper, message_ids):
    from hoshino.compat import identity

    identity.set_identity_resolver(FakeResolver())

    ev = from_adapter_event(
        make_group_event(content='查卡'), deduper=deduper,
        message_ids=message_ids, self_id=SELF_ID)

    assert ev['user_id'] == USER_VUIN
    assert ev['group_id'] == GROUP_VUIN


def test_prefix_match_overlay_and_message_replacement(resolver, deduper,
                                                      message_ids):
    from hoshino.compat.message import Message, MessageSegment

    ev = adapt(make_group_event(content='查卡'), resolver=resolver,
               deduper=deduper, message_ids=message_ids)

    ev['prefix'] = '查卡'
    ev['match'] = 'synthetic-match'
    assert ev.prefix == '查卡'
    assert ev['prefix'] == '查卡'
    assert ev['match'] == 'synthetic-match'

    replacement = Message([MessageSegment.text('替换')])
    ev.message = replacement
    assert ev.message is replacement
    assert ev.message.extract_plain_text() == '替换'


def test_message_with_only_self_mention_keeps_single_empty_text_segment(
        resolver, deduper, message_ids):
    event = make_group_event(
        content=f'<@{BOT_OPENID}>',
        mentions=make_mentions(BOT_OPENID, is_you=(BOT_OPENID,)),
    )

    ev = adapt(event, resolver=resolver, deduper=deduper,
               message_ids=message_ids)

    assert [seg.type for seg in ev.message] == ['text']
    assert ev.message[0].data['text'] == ''
    assert ev['to_me'] is True
