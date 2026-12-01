"""认领码：切流后把新 openid 锚定到既有 **vuin**（ticket 11）。

背景（spec §5.2/§5.3）：配置里只允许 **vuin**。切流前采集不到的超管/黑名单
用户，由管理员在旧 bot 私聊发一次性码；切流后用户在新 bot 输入 ``/注册 <码>``，
把当前 openid **身份锚定**到码里登记的 vuin，随后配置里的权限立即生效。

规则：

- 码是 ``secrets`` 随机的 12 位、去掉易混字符（``I/O/0/1``），默认 7 天过期；
- 只对 **VOID** 的 openid 开放：没有 override，且身份来源是 ``algorithm``
  （事件兼容层会给首条消息的 openid 自动分配 vuin，那不算“已有身份”）；
- 一次性：核销后 ``used_at`` 置位；再次使用报 ``used``；
- 失败原因分 ``invalid`` / ``used`` / ``expired`` / ``bound`` / ``taken``，
  命令层原样翻译成用户可读提示，绝不静默成功；
- 认领成功后写 ``overrides`` 行（审计用），身份来源记为 ``claim``。

本模块也负责注册 ``/注册`` 命令；:func:`register` 在 :func:`hoshino.init`
末尾调用（与插件加载解耦，认领码是基座能力，不属于任何业务插件）。
"""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone

from hoshino import log
from hoshino.identity.store import (
    IdentityConflictError,
    IdentityStore,
    SOURCE_ALGORITHM,
    TYPE_GROUP,
)

__all__ = [
    'CODE_ALPHABET',
    'CODE_LENGTH',
    'DEFAULT_TTL_DAYS',
    'DISABLED_ENV',
    'ClaimError',
    'format_code',
    'generate_code',
    'get_store',
    'handle_register',
    'is_void',
    'issue_claim_code',
    'normalize_code',
    'redeem_claim_code',
    'register',
    'set_store',
]

#: 去掉 I/O/0/1：用户在聊天窗口里手输，不能有易混字符。
CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
CODE_LENGTH = 12
DEFAULT_TTL_DAYS = 7
DISABLED_ENV = 'HOSHINO_CLAIM_DISABLED'
_TRUTHY = {'1', 'true', 'yes', 'on'}
_SEPARATORS = str.maketrans({'-': '', '－': '', '—': '', '_': '', ' ': '', '\t': ''})

USAGE_MESSAGE = '用法：/注册 <认领码>。认领码由管理员在切流前私聊发放。'
DISABLED_MESSAGE = '认领码功能当前未启用，请联系管理员。'
UNAVAILABLE_MESSAGE = '认领码库不可用（身份库未配置），请联系管理员。'
EMPTY_MESSAGE = '当前还没有发放任何认领码，请联系管理员。'
NO_IDENTITY_MESSAGE = '暂时无法识别你的账号，请稍后再试或联系管理员。'
SUCCESS_TEMPLATE = '认领成功：你的账号已绑定到 {vuin}。'

logger = log.new_logger('hoshino.claim')

_CLAIM_MESSAGES = {
    'invalid': '认领码无效，请检查是否输入正确。',
    'used': '这个认领码已经被使用过了。',
    'expired': '这个认领码已过期，请联系管理员重新发放。',
    'bound': '你的账号已经有身份了，认领码只对尚未绑定身份的新账号开放。',
    'taken': '这个认领码对应的身份已被其他账号占用，请联系管理员。',
}


class ClaimError(Exception):
    """认领失败；``reason`` 是稳定的机器可读原因码。"""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


# ------------------------------------------------------------------ 码的形态


def normalize_code(raw: str) -> str:
    """用户输入 → 库里的规范码：大写、去分隔符。"""
    return str(raw or '').strip().translate(_SEPARATORS).upper()


def format_code(code: str) -> str:
    """给用户看的形态：``ABCD-EFGH-JKLM``。"""
    code = normalize_code(code)
    return '-'.join(code[i:i + 4] for i in range(0, len(code), 4))


def generate_code() -> str:
    return ''.join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


# ------------------------------------------------------------------ 发放/核销


def issue_claim_code(store: IdentityStore, target_vuin: int, *,
                     ttl_days: int = DEFAULT_TTL_DAYS,
                     now: datetime | None = None) -> str:
    """为 ``target_vuin`` 发一张一次性码，返回规范码（12 位，不含分隔符）。"""
    target_vuin = int(target_vuin)
    if target_vuin <= 0:
        raise ValueError(f'target_vuin 必须是正整数，当前为 {target_vuin}')
    if ttl_days <= 0:
        raise ValueError(f'ttl_days 必须为正数，当前为 {ttl_days}')

    moment = _now(now)
    expires_at = moment + timedelta(days=ttl_days)
    for _ in range(32):  # 32 次重试在 32^12 空间里等同于不可能失败
        code = generate_code()
        if store.add_claim_code(code, target_vuin,
                                created_at=moment, expires_at=expires_at):
            return code
    raise RuntimeError('生成认领码连续冲突，身份库状态异常')


def redeem_claim_code(store: IdentityStore, openid: str, raw_code: str, *,
                      now: datetime | None = None) -> int:
    """核销认领码并把 ``openid`` 锚定到目标 vuin；返回目标 vuin。"""
    moment = _now(now)
    code = normalize_code(raw_code)
    record = store.get_claim_code(code) if code else None
    if record is None:
        raise ClaimError('invalid', _CLAIM_MESSAGES['invalid'])
    if record.used_at is not None:
        raise ClaimError('used', _CLAIM_MESSAGES['used'])
    if record.expires_at <= moment:
        raise ClaimError('expired', _CLAIM_MESSAGES['expired'])
    if not is_void(store, openid):
        raise ClaimError('bound', _CLAIM_MESSAGES['bound'])

    try:
        store.claim_identity(
            openid, record.target_vuin,
            note=f'认领码 {format_code(code)}（ticket 11）')
    except IdentityConflictError as exc:
        raise ClaimError('taken', _CLAIM_MESSAGES['taken']) from exc

    if not store.mark_claim_code_used(code, used_at=moment):
        # 单线程事件循环里不应出现；真出现说明码刚被另一条路径核销。
        logger.critical(
            f'认领码 {format_code(code)} 已把 {openid!r} 锚定到 {record.target_vuin}，'
            '但核销失败——码可能被并发的另一条路径使用，请人工核对')
        raise ClaimError('used', _CLAIM_MESSAGES['used'])
    logger.info(
        f'认领成功：openid={openid} → vuin={record.target_vuin}（码 {format_code(code)}）')
    return record.target_vuin


def is_void(store: IdentityStore, openid: str) -> bool:
    """``openid`` 是否还没有“真身份”（可认领）。

    事件归一化会给每个新 openid 先分配一个算法 vuin，所以“没有身份行”不是
    判据。VOID = 没有 override，且身份来源是 ``algorithm``（或还没有身份行）。
    """
    identity = store.get_identity(openid)
    if identity is None:
        return True
    if identity.type == TYPE_GROUP:
        return False
    if store.get_override(openid) is not None:
        return False
    return identity.source == SOURCE_ALGORITHM


# ------------------------------------------------------------------ 命令接线

_store: IdentityStore | None = None
_registered = False


def set_store(store: IdentityStore | None) -> None:
    """注入认领用的身份库（测试/脚本用）；``None`` 恢复默认解析器。"""
    global _store
    _store = store


def get_store() -> IdentityStore | None:
    """认领码所在的身份库；未配置时返回 ``None``（命令层给明确提示）。"""
    if _store is not None:
        return _store
    try:
        from hoshino.compat.identity import get_identity_resolver

        resolver = get_identity_resolver()
    except Exception as exc:
        logger.warning(f'认领码身份库不可用：{exc!r}')
        return None
    return getattr(resolver, 'store', None)


def claim_disabled() -> bool:
    return os.environ.get(DISABLED_ENV, '').strip().lower() in _TRUTHY


def register() -> None:
    """注册 ``/注册`` 命令；可从 :func:`hoshino.init` 重复调用（幂等）。"""
    global _registered
    if _registered:
        return
    from hoshino import service

    @service.on_command('注册', only_to_me=True)
    async def _register_command(session):
        await handle_register(session)

    _registered = True


async def handle_register(session) -> None:
    """``/注册 <code>`` 的完整逻辑；失败一律给明确提示，不抛到分发器。"""
    if claim_disabled():
        session.finish(DISABLED_MESSAGE)
        return

    raw_code = session.current_arg_text.strip()
    if not raw_code:
        session.finish(USAGE_MESSAGE)
        return

    store = get_store()
    if store is None:
        session.finish(UNAVAILABLE_MESSAGE)
        return
    if store.claim_code_count() == 0:
        session.finish(EMPTY_MESSAGE)
        return

    try:
        user_vuin = int(session.ctx.get('user_id'))
    except (TypeError, ValueError):
        session.finish(NO_IDENTITY_MESSAGE)
        return
    openid = store.vuin_to_openid(user_vuin)
    if not openid:
        session.finish(NO_IDENTITY_MESSAGE)
        return

    try:
        vuin = redeem_claim_code(store, openid, raw_code)
    except ClaimError as exc:
        reason = exc.reason if exc.reason in _CLAIM_MESSAGES else 'invalid'
        session.finish(_CLAIM_MESSAGES[reason])
        return
    # 认领后 openid 的 vuin 从算法值换成了目标值；回复必须按新 vuin 寻址，
    # 否则私聊发送会拿旧 vuin 查 openid 而失败（群聊只用 group_id，不受影响）。
    session.ctx['user_id'] = vuin
    sender = session.ctx.get('sender')
    if isinstance(sender, dict):
        sender['user_id'] = vuin
    session.finish(SUCCESS_TEMPLATE.format(vuin=vuin))


def _now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)
