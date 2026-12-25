import asyncio


QZONE_ALLOWED_RIGHTS = frozenset({1, 4, 64})


class SelfGatewayError(RuntimeError):
    pass


class NapCatSelfGateway:
    def __init__(self, call):
        self.call = call

    async def _data(self, action, params):
        try:
            response = await asyncio.wait_for(self.call(action, params), timeout=8)
            if response.get('retcode', 0) != 0 or not isinstance(response.get('data'), dict):
                raise ValueError('invalid_response')
            return response['data']
        except Exception:
            raise SelfGatewayError(action + '_failed') from None

    async def login_info(self) -> dict:
        data = await self._data('get_login_info', {})
        return {'user_id': str(data.get('user_id') or ''), 'nickname': data.get('nickname') or ''}

    async def status(self) -> dict:
        data = await self._data('get_status', {})
        online = data.get('online')
        return {'online': online if isinstance(online, bool) else None}

    async def stranger_info(self, user_id: str) -> dict:
        try:
            number = int(user_id) if str(user_id).isascii() and str(user_id).isdigit() else None
            if number is None:
                raise ValueError('invalid_user')
        except (ValueError, TypeError):
            raise SelfGatewayError('get_stranger_info_failed') from None
        data = await self._data('get_stranger_info', {'user_id': number})
        return {
            'nickname': data.get('nickname') or data.get('nick') or '',
            'signature': data.get('longNick') or data.get('long_nick') or '',
            'qq_level': data.get('qqLevel', data.get('qq_level')),
            'registered_at': data.get('regTime', data.get('reg_time')),
        }

    async def qzone_profile(self) -> dict:
        data = await self._data('get_qzone_profile', {})
        return {'name': data.get('name'), 'description': data.get('description')}

    async def qzone_posts(self, num: int = 5) -> list[dict]:
        data = await self._data('get_qzone_msg_list', {'pos': 0, 'num': num})
        return [{key: item.get(key) for key in ('content', 'time', 'is_private', 'comment_num')}
                for item in (data.get('msglist') or [])[:num] if isinstance(item, dict)]

    async def send_qzone_msg(self, content: str, *, ugc_right: int = 64) -> dict:
        if not isinstance(content, str) or not content.strip() or len(content.strip()) > 2000:
            raise ValueError('content must contain 1 to 2000 characters')
        if not isinstance(ugc_right, int) or isinstance(ugc_right, bool) or ugc_right not in QZONE_ALLOWED_RIGHTS:
            raise ValueError('invalid ugc_right')
        data = await self._data('send_qzone_msg', {'content': content.strip(), 'ugc_right': ugc_right})
        raw_time = data.get('time')
        return {'tid': str(data.get('tid') or ''),
                'time': raw_time if isinstance(raw_time, int) and not isinstance(raw_time, bool) else 0}
