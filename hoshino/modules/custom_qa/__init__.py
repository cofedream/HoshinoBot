"""自定义问答：群主/管理员设定「有人问xxx你答xxx」，群里有人发 xxx 时回答。

设定与管理指令走 ``on_prefix`` / ``on_fullmatch``（触发器链），命中后 handler
正常返回，分发器就结束这条消息，不会再透传给命令表或其它触发器。只有**回答**
走 ``Service.on_message``：它不占用触发器链「一条消息一个 handler」的位置，
所以只追加一条回复，不会拦掉 xxx 原本的功能。例如给【状态】配了回答之后，
会战监控的【状态】仍然照常返回当前排名。

查看和删除分别用【问答列表】【删除问答xxx】（也可按列表序号删），同样只对
群主/管理员开放，走触发器链、不透传。

问答按群隔离，保存在 ``~/.hoshino/custom_qa.json``。
"""

from __future__ import annotations

import json
import os
import re
from typing import Dict

from hoshino import Service, priv
from hoshino.compat.exception import SwitchException
from hoshino.typing import CQEvent

sv = Service(
    '自定义问答',
    help_='''
【有人问xxx你答xxx】设定/覆盖一条问答（仅群主或管理员）
【问答列表】查看本群已设定的问答
【删除问答xxx】按问题删除；也可用【删除问答1】按列表序号删除
群友发送 xxx 时，bot 会回答设定好的内容；xxx 原有的功能不受影响
'''.strip(),
)

DATA_PATH = os.path.expanduser('~/.hoshino/custom_qa.json')
SET_PREFIX = '有人问'
LIST_WORDS = ('问答列表', '查看问答')
DELETE_PREFIX = '删除问答'
USAGE = '格式：【有人问xxx你答xxx】（问题和回答都不能为空）'
DELETE_USAGE = '格式：【删除问答xxx】或【删除问答1】（序号来自【问答列表】）'
NO_PERMISSION = '权限不足：只有群主或管理员才能管理问答'
EMPTY_TIP = '本群还没有设定问答，可以让群主或管理员发【有人问xxx你答xxx】来添加'
MAX_QUESTION_LEN = 100
MAX_ANSWER_LEN = 1000
MESSAGE_CHUNK_LEN = 1500

# 问题取到第一个「你答」为止，回答可以继续包含「你答」
_SET_RE = re.compile(r'^(?P<question>.+?)你答(?P<answer>.+)$', re.S)


def _load_data() -> Dict[str, Dict[str, str]]:
    """读取问答表；文件缺失/损坏时按空表处理，不让插件加载失败。"""
    try:
        with open(DATA_PATH, encoding='utf-8') as f:
            raw = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        sv.logger.warning(f'自定义问答数据读取失败，按空表处理：{exc!r}')
        return {}

    if not isinstance(raw, dict):
        sv.logger.warning('自定义问答数据格式不对（顶层不是对象），按空表处理')
        return {}

    data: Dict[str, Dict[str, str]] = {}
    for group_id, qa in raw.items():
        if not isinstance(qa, dict):
            continue
        data[str(group_id)] = {
            str(question): str(answer)
            for question, answer in qa.items()
            if str(question).strip() and str(answer).strip()
        }
    return data


def _save_data(data: Dict[str, Dict[str, str]]) -> None:
    """原子写：先写临时文件再替换，避免进程中断留下半个 json。"""
    directory = os.path.dirname(DATA_PATH)
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp_path = f'{DATA_PATH}.tmp'
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, DATA_PATH)


def _split_message(text: str, limit: int = MESSAGE_CHUNK_LEN):
    """按行把长文本切成多条消息，避免问答多了以后超过单条消息上限。"""
    chunks, current = [], ''
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ''
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit:
            chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)
    return chunks


_data = _load_data()


@sv.on_prefix(SET_PREFIX)
async def set_qa(bot, ev: CQEvent):
    """【有人问xxx你答xxx】设定问答；处理完这条消息即结束，不再继续透传。"""
    text = ev.message.extract_plain_text().strip()
    match = _SET_RE.fullmatch(text)
    if match is None:
        # 「有人问」开头的普通聊天不是设定指令，交回触发器链继续匹配
        raise SwitchException()

    if not priv.check_priv(ev, priv.ADMIN):
        await bot.send(ev, '权限不足：只有群主或管理员才能设定问答')
        return

    question = match.group('question').strip()
    answer = match.group('answer').strip()
    if not question or not answer:
        await bot.send(ev, USAGE)
        return
    if len(question) > MAX_QUESTION_LEN or len(answer) > MAX_ANSWER_LEN:
        await bot.send(
            ev,
            f'设定失败：问题最多 {MAX_QUESTION_LEN} 字，'
            f'回答最多 {MAX_ANSWER_LEN} 字')
        return

    group_id = str(ev.group_id)
    group_data = _data.setdefault(group_id, {})
    previous = group_data.get(question)
    group_data[question] = answer
    try:
        _save_data(_data)
    except OSError as exc:
        # 落盘失败就回滚内存，避免本次运行里出现「已设定」的假象
        if previous is None:
            group_data.pop(question, None)
        else:
            group_data[question] = previous
        sv.logger.exception(f'自定义问答保存失败：{exc!r}')
        await bot.send(ev, '设定失败：保存问答数据出错，请稍后再试')
        return

    await bot.send(ev, '已设定')


@sv.on_fullmatch(LIST_WORDS)
async def list_qa(bot, ev: CQEvent):
    """【问答列表】查看本群全部问答。"""
    if not priv.check_priv(ev, priv.ADMIN):
        await bot.send(ev, NO_PERMISSION)
        return

    group_data = _data.get(str(ev.group_id), {})
    if not group_data:
        await bot.send(ev, EMPTY_TIP)
        return

    lines = [f'本群已设定 {len(group_data)} 条问答：']
    for index, (question, answer) in enumerate(group_data.items(), 1):
        lines.append(f'{index}. {question}\n   答：{answer}')
    for chunk in _split_message('\n'.join(lines)):
        await bot.send(ev, chunk)


@sv.on_prefix(DELETE_PREFIX)
async def delete_qa(bot, ev: CQEvent):
    """【删除问答xxx】按问题删除，也支持【删除问答1】按列表序号删除。"""
    if not priv.check_priv(ev, priv.ADMIN):
        await bot.send(ev, NO_PERMISSION)
        return

    target = ev.message.extract_plain_text().strip()
    if not target:
        await bot.send(ev, DELETE_USAGE)
        return

    group_id = str(ev.group_id)
    group_data = _data.get(group_id, {})
    if not group_data:
        await bot.send(ev, EMPTY_TIP)
        return

    question = target
    if target.isdigit():
        index = int(target)
        questions = list(group_data)
        if 1 <= index <= len(questions):
            question = questions[index - 1]
    if question not in group_data:
        await bot.send(
            ev, f'没有找到问答「{target}」，发【问答列表】查看已设定的问题')
        return

    previous = group_data.pop(question)
    try:
        _save_data(_data)
    except OSError as exc:
        group_data[question] = previous
        sv.logger.exception(f'自定义问答保存失败：{exc!r}')
        await bot.send(ev, '删除失败：保存问答数据出错，请稍后再试')
        return

    await bot.send(ev, f'已删除问答「{question}」')


@sv.on_message('group')
async def answer_qa(bot, ev: CQEvent):
    """命中本群已设定的问题就回答；不阻塞后续触发器。"""
    question = ev.message.extract_plain_text().strip()
    if not question:
        return
    answer = _data.get(str(ev.group_id), {}).get(question)
    if answer is None:
        return
    await bot.send(ev, answer)
