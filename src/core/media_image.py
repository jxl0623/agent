"""Image conversion for vision requests; original media bytes stay untouched."""

from io import BytesIO

from PIL import Image


MAX_VISION_IMAGE_EDGE = 1568


def thumbnail_for_vision(data: bytes) -> bytes:
    with Image.open(BytesIO(data)) as image:
        image.thumbnail(
            (MAX_VISION_IMAGE_EDGE, MAX_VISION_IMAGE_EDGE),
            Image.Resampling.LANCZOS,
        )
        if image.mode in {'RGBA', 'LA'} or 'transparency' in image.info:
            foreground = image.convert('RGBA')
            background = Image.new('RGBA', foreground.size, (255, 255, 255, 255))
            background.alpha_composite(foreground)
            converted = background.convert('RGB')
        else:
            converted = image.convert('RGB')

        output = BytesIO()
        converted.save(output, format='JPEG')
    return output.getvalue()
