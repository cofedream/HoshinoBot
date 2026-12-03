from hoshino import Service, priv
from hoshino.typing import CQEvent

sv = Service('_help_', manage_priv=priv.SUPERUSER, visible=False)

HOST_MANUAL_HEAD = '''
====================
= HoshinoBot 帮助 =
====================
发送 [帮助分类名] 查看该分类的服务列表
发送 [帮助服务名] 查看单个服务的完整说明
'''.strip()


def has_help(service: Service) -> bool:
    """服务是否真的有可展示的帮助文本（None / 空串 / 纯空白都算没有）。"""
    return bool((service.help or '').strip())


def visible_bundles():
    """当前至少有一个「可见且有帮助说明」服务的分类（bundle）名。"""
    return [
        name for name, services in Service.get_bundles().items()
        if any(service.visible and has_help(service) for service in services)
    ]


def gen_host_manual():
    """宿主级帮助入口：不写死任何模块/游戏内容，只索引已加载的服务。"""
    bundles = visible_bundles()
    if bundles:
        usage = '当前可用分类：' + ' '.join(f'[帮助{name}]' for name in bundles)
    else:
        usage = '当前没有可用的帮助分类'
    return '\n'.join([
        HOST_MANUAL_HEAD,
        '',
        usage,
        '',
        '[lssv] 查看各服务开关状态',
        '',
        '基于开源项目 HoshinoBot 修改：github.com/Ice9Coffee/HoshinoBot',
        '本仓库：github.com/cofedream/HoshinoBot',
    ])


def gen_service_manual(service: Service, gid: int):
    if not has_help(service):
        return f'{service.name}：暂无详细说明'
    spit_line = '=' * max(0, 18 - len(service.name))
    manual = [f"|{'○' if service.check_enabled(gid) else '×'}| {service.name} {spit_line}"]
    manual.append(service.help)
    return '\n'.join(manual)


def gen_bundle_manual(bundle_name, service_list, gid):
    """分类帮助只列有说明的服务，避免空壳和把整段 help_ 一次性展开。"""
    services = sorted(
        (s for s in service_list if s.visible and has_help(s)),
        key=lambda s: s.name)
    manual = [bundle_name]
    if not services:
        manual.append('该分类暂无帮助说明')
        return '\n'.join(manual)

    manual.extend([
        '发送 [帮助服务名] 查看单个服务的完整说明',
        '',
    ])
    for s in services:
        mark = '○' if s.check_enabled(gid) else '×'
        manual.append(f'|{mark}| {s.name}')
    return '\n'.join(manual)


@sv.on_prefix('help', '帮助')
@sv.on_suffix('help', '帮助')
async def send_help(bot, ev: CQEvent):
    gid = ev.group_id
    arg = ev.message.extract_plain_text().strip()
    bundles = Service.get_bundles()
    services = Service.get_loaded_services()
    if not arg:
        await bot.send(ev, gen_host_manual())
    elif arg in bundles:
        msg = gen_bundle_manual(arg, bundles[arg], gid)
        await bot.send(ev, msg)
    elif arg in services:
        s = services[arg]
        msg = gen_service_manual(s, gid)
        await bot.send(ev, msg)
    else:
        await bot.send(ev, f'未找到帮助：{arg}\n发送 [帮助] 查看可用分类')
