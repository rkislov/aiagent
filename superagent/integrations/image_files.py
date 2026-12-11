"""Validate private photo uploads and prepare browser-compatible copies."""

import io
from contextlib import contextmanager
from threading import BoundedSemaphore

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener


IMAGE_MIME = {
    'heic': 'image/heic', 'heif': 'image/heif',
    'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp',
}
_FORMATS = {'heic': 'HEIF', 'heif': 'HEIF', 'jpg': 'JPEG', 'jpeg': 'JPEG', 'png': 'PNG', 'webp': 'WEBP'}
MAX_IMAGE_PIXELS = 64_000_000
PREVIEW_MAX_BYTES = 300_000
_decode_slot = BoundedSemaphore(1)

register_heif_opener(thumbnails=False, depth_images=False, aux_images=False, decode_threads=1)


@contextmanager
def _decoded_image(stream, extension):
    with _decode_slot:
        try:
            with Image.open(stream, formats=(_FORMATS[extension],)) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise ValueError('Разрешение изображения превышает 64 мегапикселя')
                image.load()
                yield image
        except Image.DecompressionBombError:
            raise ValueError('Разрешение изображения превышает 64 мегапикселя') from None
        except (OSError, EOFError, SyntaxError):
            raise ValueError('Изображение повреждено или его формат не соответствует расширению файла') from None


def check_image(stream, extension):
    with _decoded_image(stream, extension):
        pass


def resized_image(stream, extension, max_side):
    with _decoded_image(stream, extension) as image:
        ImageOps.exif_transpose(image, in_place=True)
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        if 'A' in image.getbands() or 'transparency' in image.info:
            with image.convert('RGBA') as layer:
                rgb = Image.new('RGB', layer.size, 'white')
                rgb.paste(layer, mask=layer.getchannel('A'))
        else:
            rgb = image.convert('RGB')
        rgb.info.clear()
        return rgb


def image_preview(stream, extension):
    with resized_image(stream, extension, 1536) as photo:
        for max_side in (1536, 1024, 640):
            photo.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            for quality in (87, 72, 50):
                with io.BytesIO() as output:
                    photo.save(output, 'JPEG', quality=quality)
                    if output.tell() <= PREVIEW_MAX_BYTES:
                        return output.getvalue()
    raise ValueError('Не удалось подготовить превью изображения')
