"""HoshinoBot nb2 入口：初始化 driver + adapter-qq，然后进入 nb2 事件循环。"""

import os

# httpx 只认 http:// / https:// / socks5:// / socks5h://，但不少代理软件会导出
# ALL_PROXY=socks://127.0.0.1:7890。kanna 的 client/apiclient.py 在 import 阶段
# 就会创建 httpx.AsyncClient()，不规范化会直接抛
# ValueError: Unknown scheme for proxy URL URL('socks://...')，导致一半插件加载失败。
# 因此必须在 import hoshino 之前处理。（WebUI 在 kanna HEAD 已移除，不再有
# kanna_connection_redive_2_web 子模块。）
for _key in ('ALL_PROXY', 'all_proxy'):
    _value = os.environ.get(_key)
    if _value and _value.lower().startswith('socks://'):
        os.environ[_key] = 'socks5://' + _value[len('socks://'):]


def sanitize_no_proxy(environ=None) -> None:
    """去掉 NO_PROXY 里 httpx 不认的方括号 IPv6 条目（如本机的 `[::1]`）。

    urllib 会把 `NO_PROXY` / `no_proxy` 的每一项直接当成 httpx 的 URLPattern，
    `[::1]` 会被解析成 `Invalid port: ':1]'`，而 kanna 在 import 阶段就建
    httpx.AsyncClient，所以必须在 import hoshino 之前清洗。大小写两个变量
    取并集后写回，避免残留大小写不一致的旧值。
    """
    environ = os.environ if environ is None else environ
    entries = []
    for key in ('NO_PROXY', 'no_proxy'):
        for entry in (environ.get(key) or '').split(','):
            entry = entry.strip()
            if entry and '[' not in entry and ']' not in entry and entry not in entries:
                entries.append(entry)
    value = ','.join(entries)
    for key in ('NO_PROXY', 'no_proxy'):
        if value:
            environ[key] = value
        else:
            environ.pop(key, None)


sanitize_no_proxy()

import nonebot

import hoshino


def main() -> None:
    hoshino.init()
    if os.environ.get('HOSHINO_INIT_ONLY'):
        hoshino.logger.info('HOSHINO_INIT_ONLY=1: 初始化完成，跳过 nonebot.run()')
        return
    nonebot.run()


if __name__ == '__main__':
    main()
