from rest_framework import renderers

from bluebottle.activity_pub.processor import default_context, processor
from bluebottle.activity_pub.utils import camelize


class JSONLDRenderer(renderers.JSONRenderer):
    media_type = 'application/ld+json'
    format = 'application/ld+json'

    def render(self, data, accepted_media_type=None, renderer_context=None):
        if data:
            camelized = camelize(data, False)
            camelized['@context'] = default_context
            data = processor.compact(camelized, default_context, {})

        return super().render(data, accepted_media_type, renderer_context)


class ActivityJSONRenderer(JSONLDRenderer):
    """
    The same documents, for clients that ask for application/activity+json: ActivityStreams
    2.0 defines that media type as equivalent to application/ld+json with the
    activitystreams profile.
    """
    media_type = 'application/activity+json'
    format = 'activity+json'
