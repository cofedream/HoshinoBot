import base64
import os
from urllib.parse import urljoin
from urllib.request import pathname2url

from hoshino.compat.message import MessageSegment

import hoshino

class ResObj:
    def __init__(self, res_path):
        res_dir = os.path.expanduser(hoshino.config.RES_DIR)
        fullpath = os.path.abspath(os.path.join(res_dir, res_path))
        if not fullpath.startswith(os.path.abspath(res_dir)):
            raise ValueError('Cannot access outside RESOUCE_DIR')
        self.__path = os.path.normpath(res_path)

    @property
    def url(self):
        """资源文件的url，供Onebot（或其他远程服务）使用"""
        return urljoin(hoshino.config.RES_URL, pathname2url(self.__path))

    @property
    def path(self):
        """资源文件的路径，供Hoshino内部使用"""
        return os.path.join(hoshino.config.RES_DIR, self.__path)

    @property
    def exist(self):
        return os.path.exists(self.path)


def _file2b64(path):
    """把资源文件读成 ``base64://`` 串，供 nb2 出站上传。

    nb1 走 ``util.pic2b64(self.open())``，即先用 PIL 解码再统一存成 PNG。
    nb2 的测试/早期环境尚未装 Pillow（插件依赖随模块票补入），这里直接
    编码原始文件字节；协议内仍是合法图片消息，且省掉一次重编码。
    """
    with open(path, 'rb') as f:
        return 'base64://' + base64.b64encode(f.read()).decode()


class ResImg(ResObj):
    @property
    def cqcode(self) -> MessageSegment:
        if hoshino.config.RES_PROTOCOL == 'http':
            return MessageSegment.image(self.url)
        elif hoshino.config.RES_PROTOCOL == 'file':
            return MessageSegment.image(f'file:///{os.path.abspath(self.path)}')
        else:
            try:
                return MessageSegment.image(_file2b64(self.path))
            except Exception as e:
                hoshino.logger.exception(e)
                return MessageSegment.text('[图片出错]')

    def open(self):
        """返回 PIL Image；Pillow 延迟导入，未安装时只影响本方法。"""
        from PIL import Image

        try:
            return Image.open(self.path)
        except FileNotFoundError:
            hoshino.logger.error(f'缺少图片资源：{self.path}')
            raise


def get(path, *paths):
    return ResObj(os.path.join(path, *paths))

def img(path, *paths):
    return ResImg(os.path.join('img', path, *paths))
