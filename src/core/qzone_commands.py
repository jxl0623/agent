from src.channels.qq_self import SelfGatewayError
from src.utils.logger import logger


QZONE_USAGE = '用法：/qzone post [--dry-run] [--private|--friends|--public] <正文>（默认仅自己可见，最多 2000 字）'
QZONE_MAX_CONTENT_CHARS = 2000
_RIGHTS = {'--private': 64, '--friends': 4, '--public': 1}
_VISIBILITY = {64: '仅自己可见', 4: '好友可见', 1: '所有人可见'}


def is_qzone_command(command: str) -> bool:
    return bool(command.split()) and command.split(maxsplit=1)[0] == '/qzone'


class QzoneCommands:
    def __init__(self, gateway):
        self.gateway = gateway

    async def execute(self, command: str) -> str:
        if not is_qzone_command(command):
            raise ValueError('unsupported qzone command')
        parts = command.split(maxsplit=2)
        if len(parts) < 3 or parts[1] != 'post':
            return QZONE_USAGE
        content = parts[2].strip()
        dry_run = False
        permission = None
        while content.startswith('--'):
            option = content.split(maxsplit=1)
            flag = option[0]
            if flag == '--dry-run' and not dry_run:
                dry_run = True
            elif flag in _RIGHTS and permission is None:
                permission = _RIGHTS[flag]
            else:
                return QZONE_USAGE
            content = option[1].strip() if len(option) == 2 else ''
        if not content:
            return QZONE_USAGE
        if len(content) > QZONE_MAX_CONTENT_CHARS:
            return '说说正文太长了，请控制在 2000 字以内。'
        ugc_right = permission if permission is not None else 64
        visibility = _VISIBILITY[ugc_right]
        if dry_run:
            return f'QQ 空间说说预览（{visibility}，{len(content)} 字，未实际发送）：\n{content}'
        try:
            result = await self.gateway.send_qzone_msg(content, ugc_right=ugc_right)
        except SelfGatewayError as exc:
            logger.warning('[QQ空间发表失败] error_type={}', type(exc).__name__)
            return '发表 QQ 空间说说失败（或请求超时，结果未知），系统不会自动重试。请先手动检查空间是否已发出，确认未发出后再重发。'
        return f"QQ 空间说说已发表（{visibility}）。tid：{result.get('tid') or '未返回'}"
