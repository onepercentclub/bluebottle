import re
from rest_framework import generics, renderers, serializers, exceptions

from bluebottle.activity_pub.adapters import adapter
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.organizations.models import Organization
from bluebottle.activity_pub.serializers.base import ActivityPubSerializer


class WebFingerRenderer(renderers.JSONRenderer):
    media_type = 'application/jrd+json'


def to_webfinger(actor):
    data = ActivityPubSerializer().to_representation(actor)
    return {
        'subject': actor.webfinger_uri,
        'aliases': [data['id']],
        'links': [{
            'rel': 'self',
            'type': "application/activity+json",
            'href': data['id']
        }]

    }


class WebFingerSerializer(serializers.Serializer):
    def to_representation(self, obj):
        data = ActivityPubSerializer().to_representation(obj)
        return {
            'subject': obj.webfinger_uri,
            'aliases': [data['id']],
            'links': [{
                'rel': 'self',
                'type': "application/activity+json",
                'href': data['id']
            }]

        }


class WebFingerView(generics.RetrieveAPIView):
    renderer_classes = [WebFingerRenderer]
    serializer_class = WebFingerSerializer

    def get_actor(self, organization):
        if hasattr(organization, 'activity_pub_model'):
            return organization.activity_pub_model
        return adapter.sync(organization)

    def get_object(self):
        try:
            resource = self.request.GET['resource']
        except KeyError:
            raise exceptions.ValidationError()

        base_url = f'{self.request.scheme}://{self.request.get_host()}'

        if re.match(f'{base_url}/?$', resource):
            settings = SitePlatformSettings.load()

            if settings.organization:
                return self.get_actor(settings.organization)

        # Organization.get_absolute_url(): <base>/<language>/organizations/<pk>/<slug>/activities/list
        match = re.match(rf'{re.escape(base_url)}/[^/]+/organizations/(\d+)(/.*)?$', resource)
        if match:
            organization = Organization.objects.filter(pk=match.group(1)).first()

            # Organizations adopted from another platform are not our actors
            if organization and not hasattr(organization, 'origin'):
                return self.get_actor(organization)

        raise exceptions.NotFound()
