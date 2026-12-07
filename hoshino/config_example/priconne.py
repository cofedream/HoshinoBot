class arena:
    AUTH_KEY = ""


class chara:
    # 角色头像下载源，按优先级从前往后尝试
    # 'bilibili'：bwiki（wiki.biligame.com/pcr），国内网络更快
    # 'estertion'：干炸里脊资源站（redive.estertion.win）
    # 留空或不写本类时使用默认值 ("bilibili", "estertion")
    ICON_SOURCES = ("bilibili", "estertion")
