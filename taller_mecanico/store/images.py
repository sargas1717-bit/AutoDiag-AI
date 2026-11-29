import io

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.utils.text import slugify
from PIL import Image, ImageOps, UnidentifiedImageError

THUMBNAIL_MAX_SIZE = (480, 480)
THUMBNAIL_QUALITY = 76


def optimize_product_thumbnail(uploaded_file, *, sku='producto'):
    """Resize and compress a product image into a lightweight WebP thumbnail."""
    if hasattr(uploaded_file, 'seek'):
        uploaded_file.seek(0)

    try:
        with Image.open(uploaded_file) as img:
            img = ImageOps.exif_transpose(img)
            img.thumbnail(THUMBNAIL_MAX_SIZE, Image.Resampling.LANCZOS)
            has_alpha = img.mode in ('RGBA', 'LA') or (
                img.mode == 'P' and 'transparency' in img.info
            )
            target_mode = 'RGBA' if has_alpha else 'RGB'
            if img.mode != target_mode:
                img = img.convert(target_mode)

            buffer = io.BytesIO()
            img.save(
                buffer,
                format='WEBP',
                quality=THUMBNAIL_QUALITY,
                method=6,
            )
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError('El archivo seleccionado no es una imagen válida.') from exc

    stem = slugify(sku) or 'producto'
    return ContentFile(buffer.getvalue(), name=f'{stem}.webp')
