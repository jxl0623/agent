import asyncio
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.media import MediaStore
from src.core import media_ingest as media_ingest_module
from src.core.media_ingest import MAX_IMAGE_BYTES, UNREADABLE_IMAGE, InboundMediaIngestor
from src.storage.db import connect, migrate


NOW = datetime(2026, 11, 29, 2, tzinfo=timezone.utc)
PNG = b'\x89PNG\r\n\x1a\nsynthetic-png'
JPEG = b'\xff\xd8\xffsynthetic-jpeg'
GIF = b'GIF89asynthetic-gif'


class MockMessage:
    def __init__(self, text='', images=()):
        self.text = text
        self._images = list(images)

    def filter_image(self):
        return self._images


def image(*, file='', url=None, file_id=None, file_size=None, file_name=None):
    return SimpleNamespace(
        file=file,
        url=url,
        file_id=file_id,
        file_size=file_size,
        file_name=file_name,
    )


async def public_host_resolver(_host, _port):
    return ('93.184.216.34',)


def make_ingestor(store, *, url_downloader=None, allowed_local_roots=(), host_resolver=public_host_resolver):
    return InboundMediaIngestor(
        store,
        url_downloader=url_downloader,
        host_resolver=host_resolver,
        allowed_local_roots=allowed_local_roots,
    )


@pytest.fixture
def media_ingestor(tmp_path):
    with closing(connect(tmp_path / 'ingest.db')) as con:
        migrate(con)
        store = MediaStore(con, tmp_path / 'media')
        yield con, store, make_ingestor(store, allowed_local_roots=(tmp_path,))


def test_pure_local_image_is_saved_unlinked_and_text_is_empty(media_ingestor, tmp_path):
    con, store, ingestor = media_ingestor
    source = tmp_path / 'pure.png'
    source.write_bytes(PNG)
    event = SimpleNamespace(message=MockMessage(images=[image(file=str(source))]))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.text == ''
    assert len(result.images) == 1
    assert result.images[0].position == 0
    assert result.images[0].media_id is not None
    assert result.images[0].fallback is None
    assert con.execute('SELECT count(*) FROM messages').fetchone()[0] == 0
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 0
    assert store.for_message('owner', 1) == []


def test_mixed_text_and_images_keep_text_and_image_order(media_ingestor, tmp_path):
    con, store, ingestor = media_ingestor
    payloads = [PNG, JPEG, GIF]
    sources = []
    for index, payload in enumerate(payloads):
        source = tmp_path / f'image-{index}.bin'
        source.write_bytes(payload)
        sources.append(source)
    event = SimpleNamespace(message=MockMessage(
        text='看这里，再看最后一张',
        images=[image(file=str(path)) for path in sources],
    ))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.text == '看这里，再看最后一张'
    assert [item.position for item in result.images] == [0, 1, 2]
    assert all(item.media_id is not None for item in result.images)
    assert [item.data for item in result.images] == payloads
    assert [item.mime for item in result.images] == ['image/png', 'image/jpeg', 'image/gif']
    rows = con.execute('SELECT path FROM media ORDER BY id').fetchall()
    assert [Path(row['path']).read_bytes() for row in rows] == payloads
    assert con.execute('SELECT count(*) FROM message_media').fetchone()[0] == 0
    assert store.for_message('owner', 1) == []


def test_only_first_four_images_are_processed(media_ingestor, tmp_path):
    con, _, ingestor = media_ingestor
    sources = []
    for index in range(5):
        source = tmp_path / f'image-{index}.png'
        source.write_bytes(b'\x89PNG\r\n\x1a\n' + bytes([index]))
        sources.append(source)
    event = SimpleNamespace(message=MockMessage(images=[image(file=str(path)) for path in sources]))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert len(result.images) == 4
    assert result.unprocessed_count == 1
    assert result.notices == ('还有 1 张图片未处理',)
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 4


def test_oversized_image_is_skipped(media_ingestor):
    con, _, ingestor = media_ingestor
    event = SimpleNamespace(message=MockMessage(images=[
        image(file='missing.png', file_size=MAX_IMAGE_BYTES + 1),
    ]))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.images[0].media_id is None
    assert result.images[0].fallback == UNREADABLE_IMAGE
    assert result.notices == (UNREADABLE_IMAGE,)
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0


def test_downloaded_oversized_image_is_skipped(media_ingestor):
    con, _, _ = media_ingestor
    oversized = b'\x89PNG\r\n\x1a\n' + b'x' * MAX_IMAGE_BYTES

    async def download(_url, _limit):
        return oversized, 'image/png'

    ingestor = make_ingestor(MediaStore(con, media_ingestor[1].media_dir), url_downloader=download)
    event = SimpleNamespace(message=MockMessage(images=[image(url='https://images.example/test.png')]))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.images[0].fallback == UNREADABLE_IMAGE
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0


def test_non_image_mime_and_bad_content_are_rejected(media_ingestor):
    con, _, _ = media_ingestor

    async def download(_url, _limit):
        return b'<html>not an image</html>', 'image/png'

    ingestor = make_ingestor(MediaStore(con, media_ingestor[1].media_dir), url_downloader=download)
    event = SimpleNamespace(message=MockMessage(images=[image(url='https://images.example/not-image')]))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.images[0].fallback == UNREADABLE_IMAGE
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0


def test_url_download_failure_does_not_discard_text_or_next_image(media_ingestor, tmp_path):
    con, _, _ = media_ingestor
    local = tmp_path / 'valid.png'
    local.write_bytes(PNG)

    async def download(url, _limit):
        assert url == 'https://images.example/fail.png'
        raise TimeoutError

    ingestor = make_ingestor(
        MediaStore(con, media_ingestor[1].media_dir),
        url_downloader=download,
        allowed_local_roots=(tmp_path,),
    )
    event = SimpleNamespace(message=MockMessage(
        text='caption text',
        images=[image(url='https://images.example/fail.png'), image(file=str(local))],
    ))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.text == 'caption text'
    assert [item.fallback for item in result.images] == [UNREADABLE_IMAGE, None]
    assert result.images[1].media_id is not None
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 1


def test_url_download_timeout_is_degraded_per_image(media_ingestor, monkeypatch):
    con, _, _ = media_ingestor
    monkeypatch.setattr(media_ingest_module, 'DOWNLOAD_TIMEOUT_SECONDS', 0.001)

    async def download(_url, _limit):
        await asyncio.sleep(0.02)
        return PNG, 'image/png'

    ingestor = make_ingestor(MediaStore(con, media_ingestor[1].media_dir), url_downloader=download)
    event = SimpleNamespace(message=MockMessage(
        text='保留文本', images=[image(url='https://images.example/slow.png')],
    ))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.text == '保留文本'
    assert result.images[0].fallback == UNREADABLE_IMAGE
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0


def test_file_id_uses_napcat_get_file_api(media_ingestor):
    con, _, _ = media_ingestor
    calls = []

    async def get_file(file_id):
        calls.append(file_id)
        return SimpleNamespace(
            file='', url='https://images.example/platform.png', file_size=len(PNG),
        )

    async def download(url, _limit):
        assert url == 'https://images.example/platform.png'
        return PNG, 'image/png'

    ingestor = make_ingestor(MediaStore(con, media_ingestor[1].media_dir), url_downloader=download)
    event = SimpleNamespace(
        message=MockMessage(images=[image(file_id='platform-file-id')]),
        api=SimpleNamespace(get_file=get_file),
    )

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert calls == ['platform-file-id']
    assert result.images[0].media_id is not None
    assert result.images[0].fallback is None


def test_file_id_api_failure_degrades_without_losing_text(media_ingestor):
    con, _, _ = media_ingestor

    async def get_file(_file_id):
        raise RuntimeError('platform API unavailable')

    ingestor = make_ingestor(MediaStore(con, media_ingestor[1].media_dir))
    event = SimpleNamespace(
        message=MockMessage(text='保留这段文字', images=[image(file_id='unavailable-file')]),
        api=SimpleNamespace(get_file=get_file),
    )

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.text == '保留这段文字'
    assert result.images[0].fallback == UNREADABLE_IMAGE
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0


@pytest.mark.parametrize('field', ['url', 'file'])
def test_http_url_can_be_used_from_either_image_field(media_ingestor, field):
    con, _, _ = media_ingestor
    seen = []

    async def download(url, _limit):
        seen.append(url)
        return JPEG, 'image/jpeg'

    ingestor = make_ingestor(MediaStore(con, media_ingestor[1].media_dir), url_downloader=download)
    candidate = 'https://images.example/image.jpg'
    attributes = {'url': candidate} if field == 'url' else {'file': candidate}
    event = SimpleNamespace(message=MockMessage(images=[image(**attributes)]))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert seen == [candidate]
    assert result.images[0].media_id is not None


@pytest.mark.parametrize('host', ['127.0.0.1', '192.168.1.25', '169.254.10.20', 'localhost'])
def test_private_and_local_hosts_are_rejected_before_download(media_ingestor, host):
    con, store, _ = media_ingestor
    calls = []

    async def download(url, _limit):
        calls.append(url)
        return PNG, 'image/png'

    ingestor = make_ingestor(store, url_downloader=download)
    event = SimpleNamespace(message=MockMessage(images=[image(url=f'http://{host}/image.png')]))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.images[0].fallback == UNREADABLE_IMAGE
    assert calls == []
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0


def test_dns_resolution_rejects_non_global_addresses(media_ingestor):
    con, store, _ = media_ingestor
    calls = []

    async def private_resolver(_host, _port):
        return ('10.2.3.4',)

    async def download(url, _limit):
        calls.append(url)
        return PNG, 'image/png'

    ingestor = make_ingestor(
        store, url_downloader=download, host_resolver=private_resolver,
    )
    event = SimpleNamespace(message=MockMessage(
        images=[image(url='https://images.example/private.png')],
    ))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.images[0].fallback == UNREADABLE_IMAGE
    assert calls == []
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0


def test_redirect_to_private_host_is_rejected_before_second_request(media_ingestor, monkeypatch):
    _, store, _ = media_ingestor
    requested = []

    class RedirectResponse:
        status = 302
        headers = {'Location': 'http://192.168.1.25/private.png'}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

    class FakeSession:
        def __init__(self, *, connector, **_kwargs):
            self.connector = connector

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            await self.connector.close()
            return None

        def get(self, url, *, allow_redirects):
            assert allow_redirects is False
            requested.append(url)
            return RedirectResponse()

    monkeypatch.setattr(
        media_ingest_module.aiohttp, 'ClientSession', lambda **kwargs: FakeSession(**kwargs),
    )
    ingestor = make_ingestor(store)

    with pytest.raises(ValueError, match='non-global'):
        asyncio.run(ingestor._download_url('https://images.example/start.png', MAX_IMAGE_BYTES))

    assert requested == ['https://images.example/start.png']


def test_local_file_requires_an_explicit_allowed_root(media_ingestor, tmp_path):
    con, store, _ = media_ingestor
    source = tmp_path / 'local.png'
    source.write_bytes(PNG)
    ingestor = make_ingestor(store)
    event = SimpleNamespace(message=MockMessage(images=[image(file=str(source))]))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.images[0].fallback == UNREADABLE_IMAGE
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0


def test_local_file_outside_allowed_roots_is_rejected(media_ingestor, tmp_path):
    con, store, _ = media_ingestor
    allowed = tmp_path / 'allowed'
    allowed.mkdir()
    outside = tmp_path / 'outside.png'
    outside.write_bytes(PNG)
    ingestor = make_ingestor(store, allowed_local_roots=(allowed,))
    event = SimpleNamespace(message=MockMessage(images=[image(file=str(outside))]))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.images[0].fallback == UNREADABLE_IMAGE
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0


def test_local_symlink_cannot_escape_allowed_root(media_ingestor, tmp_path):
    con, store, _ = media_ingestor
    allowed = tmp_path / 'allowed'
    allowed.mkdir()
    outside = tmp_path / 'outside.png'
    outside.write_bytes(PNG)
    link = allowed / 'image.png'
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip('Windows account cannot create symlinks')
    ingestor = make_ingestor(store, allowed_local_roots=(allowed,))
    event = SimpleNamespace(message=MockMessage(images=[image(file=str(link))]))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.images[0].fallback == UNREADABLE_IMAGE
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0


def test_get_file_local_path_obeys_allowed_roots(media_ingestor, tmp_path):
    con, store, _ = media_ingestor
    allowed = tmp_path / 'allowed'
    allowed.mkdir()
    outside = tmp_path / 'outside.png'
    outside.write_bytes(PNG)

    async def get_file(_file_id):
        return SimpleNamespace(file=str(outside), url=None, file_size=len(PNG))

    ingestor = make_ingestor(store, allowed_local_roots=(allowed,))
    event = SimpleNamespace(
        message=MockMessage(images=[image(file_id='local-file-id')]),
        api=SimpleNamespace(get_file=get_file),
    )

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW))

    assert result.images[0].fallback == UNREADABLE_IMAGE
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0



def test_media_store_failure_is_reported_for_only_that_image(media_ingestor, tmp_path, monkeypatch):
    con, store, ingestor = media_ingestor
    source = tmp_path / 'valid.png'
    source.write_bytes(PNG)

    def fail_add(*args, **kwargs):
        raise OSError('disk full')

    monkeypatch.setattr(store, 'add', fail_add)
    result = asyncio.run(ingestor.ingest(
        SimpleNamespace(message=MockMessage(text='keep text', images=[image(file=str(source))])),
        'owner', NOW,
    ))

    assert result.text == 'keep text'
    assert result.images[0].fallback == UNREADABLE_IMAGE
    assert result.images[0].data is None
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 0


def test_max_images_limits_download_and_counts_unprocessed(media_ingestor, tmp_path):
    con, _, ingestor = media_ingestor
    sources = []
    for index in range(3):
        source = tmp_path / f'quota-{index}.png'
        source.write_bytes(b'\x89PNG\r\n\x1a\n' + bytes([index]))
        sources.append(source)
    event = SimpleNamespace(message=MockMessage(images=[image(file=str(path)) for path in sources]))

    result = asyncio.run(ingestor.ingest(event, 'owner', NOW, max_images=1))

    assert [item.position for item in result.images] == [0]
    assert result.unprocessed_count == 2
    assert con.execute('SELECT count(*) FROM media').fetchone()[0] == 1
