"""ticket 09 验收：botmanage 的 ``帮助`` / ``服务`` 命令不改代码可运行。

用子进程隔离全局注册表与 nb2 包 shim；插件文件本身没有任何改动。
"""


def test_botmanage_help_and_service_commands_run_unmodified(run_python):
    code = r'''
import asyncio

import hoshino
from hoshino.compat.nonebot import install_nonebot_shims
install_nonebot_shims()

# 插件原文件：from hoshino import Service, priv / from nonebot import ...
import hoshino.modules.botmanage.help  # noqa: F401
import hoshino.modules.botmanage.service_manage  # noqa: F401

from hoshino import msghandler
from hoshino.compat.event import CQEvent
from hoshino.compat.message import Message


class FakeBot:
    def __init__(self):
        self.sent = []
        self.config = hoshino.config

    def remember_event(self, event):
        pass

    async def send(self, event, message, at_sender=False, **kwargs):
        self.sent.append((str(message), at_sender))


def make_event(text, message_id, role='admin'):
    return CQEvent({
        'post_type': 'message',
        'message_type': 'group',
        'self_id': 4011264549,
        'user_id': 700002,
        'group_id': 800001,
        'message_id': message_id,
        'raw_message_id': f'ROBOT1.0_{message_id}',
        'message': Message(text),
        'raw_message': str(text),
        'to_me': False,
        'sender': {'user_id': 700002, 'role': role},
    })


async def main():
    bot = FakeBot()
    dispatcher = msghandler.MessageDispatcher(bot=bot)

    assert await dispatcher.dispatch(bot, make_event('帮助', 1)) is True
    assert bot.sent and 'HoshinoBot 帮助' in bot.sent[0][0]
    assert '发送 [帮助分类名]' in bot.sent[0][0]

    assert await dispatcher.dispatch(bot, make_event('/服务列表', 2)) is True
    assert bot.sent[-1][0].startswith('群800001服务一览：')
    print('BOTMANAGE_OK')


asyncio.run(main())
'''
    result = run_python(code)
    assert result.returncode == 0, result.stderr
    assert 'BOTMANAGE_OK' in result.stdout
