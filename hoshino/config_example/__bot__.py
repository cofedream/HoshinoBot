"""这是一份实例配置文件

把本目录里的 .py 复制到 hoshino/config/ 后再修改（不要移动/重命名整个目录）：

    cp hoshino/config_example/*.py hoshino/config/
"""

# 权限名单里的数字都是 **vuin（虚拟 QQ 号）**，不是真实 QQ 号。
# 首次部署先填 10000 占位；收到第一条消息后，从日志 `openid=… vuin=…`
# 抄下自己的 vuin 替换，详见 README 的「设置第一位超管」。

# 调试模式
DEBUG = False

BLACK_LIST = []   # 黑名单，权限为 BLACK = -999（填 vuin）
WHITE_LIST = []   # 白名单，权限为 WHITE = 51（填 vuin）
SUPERUSERS = [10000]        # 超级用户，权限为 SUPERUSER = 999（填 vuin；10000 只是占位）
NICKNAME = ''               # 机器人昵称；仅部分插件用于文案，NoneBot2 不会用昵称唤醒机器人

COMMAND_START = {'', '/'}   # 裸命令 + / 前缀（QQ 机器人菜单只发 / 开头的指令）
COMMAND_SEP = set()         # 命令分隔符（hoshino不需要该特性，保持为set()即可）

# 发送图片的协议：file（单进程默认）或 base64。
# http 仍保留，但本仓库不再内置静态文件服务；需要时自己起服务并配置 RES_URL。
RES_PROTOCOL = 'file'
# 资源库文件夹，需可读可写
RES_DIR = r'./res/'
# 仅 RES_PROTOCOL = 'http' 时需要：指向 RES_DIR 的可访问 URL
RES_URL = 'http://127.0.0.1:5000/static/'


# 启用的模块
# 初次尝试部署时请先保持默认；启用新模块前先看 README 的「模块状态」「扩展模块」。
# 已知问题（当前 NoneBot2 适配下，均不影响 bot 启动）：
# - pcrclanbattle：加载失败（缺 matplotlib；cmdv2 仍 import NoneBot 1 的
#   nonebot.NoneBot / Context_T）。不需要会战管理就把这一项注释掉。
# - groupmaster：anti_abuse.py 加载失败（缺
#   nonebot.message._check_calling_me_nickname），其余文件正常。
MODULES_ON = {
    'botmanage',
    'dice',
    'groupmaster',
    'pcrclanbattle',
    'priconne',
    # 扩展模块：先按 README「扩展模块」clone 到 hoshino/modules/，再取消注释
    # 'kanna_connection_redive_2',
    # 'pcr-query',
}

# 硬关闭的服务（填 Service 名，见「服务列表 -a」）
# 与群内的「启用/禁用」不同：这里列出的服务
#   1) 不注册定时任务（调度器里根本没有那条 job，不是靠广播空转）；
#   2) 不响应任何消息/命令；
#   3) 群管理员发「启用 xxx」会被拒绝，且不会出现在帮助面板里。
# 只有改这里并重启才能解开，属于部署方的锁。
# 例：DISABLED_SERVICES = {'pcr-arena-reminder-tw', 'pcr-arena-reminder-jp'}
DISABLED_SERVICES = set()
