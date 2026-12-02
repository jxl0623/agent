from io import BytesIO

import PIL
from PIL import Image

from src.core.media_image import thumbnail_for_vision


def _encoded_image(mode, size, color, image_format='PNG'):
    stream = BytesIO()
    Image.new(mode, size, color).save(stream, format=image_format)
    return stream.getvalue()


def test_pillow_13_is_available():
    assert PIL.__version__ == '13.0.0'


def test_thumbnail_limits_long_edge_and_preserves_aspect_ratio():
    original = _encoded_image('RGB', (3136, 1568), 'blue')
    result = thumbnail_for_vision(original)

    with Image.open(BytesIO(result)) as image:
        assert image.format == 'JPEG'
        assert image.mode == 'RGB'
        assert image.size == (1568, 784)
    assert original.startswith(b'\x89PNG\r\n\x1a\n')


def test_thumbnail_composites_transparent_pixels_on_white():
    original = _encoded_image('RGBA', (4, 4), (255, 0, 0, 0))
    result = thumbnail_for_vision(original)

    with Image.open(BytesIO(result)) as image:
        assert image.mode == 'RGB'
        assert image.getpixel((0, 0)) == (255, 255, 255)
