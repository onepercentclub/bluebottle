import re
from urllib.parse import urlparse

from django.http.request import split_domain_port
from rest_framework import generics, renderers, serializers, exceptions

from bluebottle.activity_pub.adapters import adapter
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.activity_pub.serializers.base import ActivityPubSerializer
from bluebottle.organizations.models import Organization


# Organization page on the platform, e.g. /organizations/12/my-org or /nl/organizations/12/my-org/activities/list
ORGANIZATION_PAGE_PATH = re.compile(r'^(?:/[a-z]{2}(?:-[a-zA-Z0-9]+)?)?/organizations/(?P<pk>\d+)(?:/.*)?$')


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

    def get_object(self):
        try:
            resource = self.request.GET['resource']
        except KeyError:
            raise exceptions.ValidationError()

        if re.match(f'{self.request.scheme}://{self.request.get_host()}/?$', resource):
            settings = SitePlatformSettings.load()

            if settings.organization:
                return self.get_actor(settings.organization)

        organization = self.get_page_organization(resource)
        if organization:
            return self.get_actor(organization)

        raise exceptions.NotFound()

    def get_actor(self, organization):
        if hasattr(organization, 'activity_pub_model'):
            return organization.activity_pub_model
        return adapter.sync(organization)

    def get_page_organization(self, resource):
        parsed = urlparse(resource)
        (host, _port) = split_domain_port(self.request.get_host())

        if parsed.scheme not in ('http', 'https') or parsed.hostname != host:
            return None

        match = ORGANIZATION_PAGE_PATH.match(parsed.path)
        if match:
            return Organization.objects.filter(pk=match.group('pk')).first()
