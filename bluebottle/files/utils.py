import hashlib

from django.urls import reverse
from bluebottle.utils.utils import reverse_signed


def get_default_cropbox(image, ratio=16 / 9, border=0.0):
    try:
        current_ratio = image.width / image.height
    except TypeError:
        return ''

    if current_ratio > ratio:
        new_width = image.height * ratio

        left = int((image.width / 2) - (new_width / 2))
        right = int((image.width / 2) + (new_width / 2))
        top = 0
        bottom = image.height
    else:
        new_height = image.width / ratio

        left = 0
        right = image.width

        top = int((image.height / 2) - (new_height / 2))
        bottom = int((image.height / 2) + (new_height / 2))

    if border and right > border * 2 and bottom > border * 2:
        new_width = right - left
        new_height = top - bottom

        left = left + border
        right = right - border
        top = top + border
        bottom = bottom - border

    return f'{left},{top},{right},{bottom}'


def reverse_image(name, args, file_name=None):
    from bluebottle.members.models import MemberPlatformSettings

    settings = MemberPlatformSettings.load()

    if settings.closed:
        return reverse_signed(name, args=args)

    url = reverse(name, args=args)
    if file_name:
        url = '{}?_={}'.format(url, hashlib.md5(file_name.encode('utf-8')).hexdigest())
    return url
