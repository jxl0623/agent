import asyncio
from io import BytesIO
from urllib.parse import urljoin, urlsplit

import aiohttp
from PIL import Image


class AvatarFetchError(RuntimeError):
    pass


async def fetch_qq_avatar(user_id: str, *, timeout: float = 8,
                          max_bytes: int = 1_048_576) -> tuple[bytes, str]:
    if not isinstance(user_id, str) or not user_id.isascii() or not user_id.isdigit():
        raise ValueError('invalid_avatar_user')
    url = f'https://q1.qlogo.cn/g?b=qq&nk={user_id}&s=640'
    try:
        async with asyncio.timeout(timeout), aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as session:
            for redirects in range(3):
                target = urlsplit(url)
                if (target.scheme != 'https' or target.hostname not in {'q1.qlogo.cn', 'q.qlogo.cn'}
                        or target.username is not None or target.password is not None
                        or target.port not in {None, 443}):
                    raise AvatarFetchError('avatar_invalid_url')
                async with session.get(url, allow_redirects=False) as response:
                    if response.status in {301, 302, 303, 307, 308}:
                        if redirects == 2 or not response.headers.get('Location'):
                            raise AvatarFetchError('avatar_redirect_limit')
                        url = urljoin(url, response.headers['Location'])
                        continue
                    if response.status != 200:
                        raise AvatarFetchError('avatar_http_failed')
                    mime = response.headers.get('Content-Type', '').split(';')[0].strip().lower()
                    if mime not in {'image/jpeg', 'image/png', 'image/webp'}:
                        raise AvatarFetchError('avatar_invalid_type')
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        data.extend(chunk)
                        if len(data) > max_bytes:
                            raise AvatarFetchError('avatar_too_large')
                    with Image.open(BytesIO(data)) as image:
                        if image.format not in {'JPEG', 'PNG', 'WEBP'}:
                            raise AvatarFetchError('avatar_invalid_image')
                        image.verify()
                    return bytes(data), mime
    except AvatarFetchError:
        raise
    except Exception:
        raise AvatarFetchError('avatar_fetch_failed') from None
