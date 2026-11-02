import os

# httpx 只认 http:// / https:// / socks5:// / socks5h://，但不少代理软件会导出
# ALL_PROXY=socks://127.0.0.1:7890。子模块 kanna_connection_redive_2_web 在 import
# 阶段就会创建 httpx.AsyncClient()，不规范化会直接抛
# ValueError: Unknown scheme for proxy URL URL('socks://...')，导致一半插件加载失败。
# 因此必须在 import hoshino 之前处理。
for _key in ('ALL_PROXY', 'all_proxy'):
    _value = os.environ.get(_key)
    if _value and _value.lower().startswith('socks://'):
        os.environ[_key] = 'socks5://' + _value[len('socks://'):]

import hoshino
import asyncio

bot = hoshino.init()
app = bot.asgi

if __name__ == '__main__':
    bot.run(use_reloader=False, loop=asyncio.get_event_loop())
