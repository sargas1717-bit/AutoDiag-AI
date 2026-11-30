import random
from pathlib import Path

from django import template
from django.conf import settings
from django.templatetags.static import static
from django.utils.text import slugify

register = template.Library()

_LOGO_DIR = Path(settings.BASE_DIR) / 'static' / 'thumb-logos'
_AVAILABLE_LOGOS = (
    {p.stem.lower() for p in _LOGO_DIR.glob('*.png')}
    if _LOGO_DIR.is_dir()
    else set()
)

_BRAND_ALIASES = {
    'vw': 'volkswagen',
    'chevy': 'chevrolet',
    'mercedes': 'mercedes-benz',
    'mercedes benz': 'mercedes-benz',
    'mb': 'mercedes-benz',
    'alfa': 'alfa-romeo',
    'land rover': 'land-rover',
    'range rover': 'land-rover',
    'aston martin': 'aston-martin',
    'rolls royce': 'rolls-royce',
    'great wall': 'great-wall',
}


@register.filter
def brand_logo_url(marca):
    """Return the static URL of the car brand thumbnail logo, or empty string if unavailable."""
    raw = str(marca or '').strip().lower()
    if not raw or not _AVAILABLE_LOGOS:
        return ''

    candidates = []
    if raw in _BRAND_ALIASES:
        candidates.append(_BRAND_ALIASES[raw])
    slug = slugify(raw)
    if slug:
        candidates.append(slug)
        if slug in _BRAND_ALIASES:
            candidates.append(_BRAND_ALIASES[slug])
    first_word = slug.split('-')[0] if slug else ''
    if first_word:
        candidates.append(first_word)

    for candidate in candidates:
        if candidate in _AVAILABLE_LOGOS:
            return static(f'thumb-logos/{candidate}.png')
    return ''


@register.simple_tag
def random_brand_logos(count=36):
    """Return a randomized sample of available car brand logos for the carousel."""
    if not _AVAILABLE_LOGOS:
        return []
    pool = list(_AVAILABLE_LOGOS)
    sample_size = min(int(count), len(pool))
    chosen = random.sample(pool, sample_size)
    return [
        {
            'name': slug.replace('-', ' ').title(),
            'url': static(f'thumb-logos/{slug}.png'),
        }
        for slug in chosen
    ]
