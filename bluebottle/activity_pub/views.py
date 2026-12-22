import logging

from django.db import connection
from django.http.response import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.utils.functional import cached_property
from rest_framework import generics, status, response

from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.authentication import HTTPSignatureAuthentication
from bluebottle.activity_pub.models import (
    Accept, ActivityPubModel, Follow, ImpactMeasurement, Inbox, Tombstone
)
from bluebottle.activity_pub.parsers import ActivityJSONParser, JSONLDParser
from bluebottle.activity_pub.permissions import (
    ActivityPubPermission, InboxPermission, IsOrganizationOwnerOrStaff
)
from bluebottle.activity_pub.renderers import ActivityJSONRenderer, JSONLDRenderer
from bluebottle.activity_pub.serializers.base import ActivityPubSerializer
from bluebottle.activity_pub.serializers.json_api import (
    AcceptSerializer, FollowSerializer, ImpactMeasurementSerializer
)
from bluebottle.celery import app
from bluebottle.clients.utils import LocalTenant
from bluebottle.organizations.models import Organization
from bluebottle.utils.permissions import IsAuthenticated, TenantConditionalOpenClose
from bluebottle.utils.views import (
    CreateAPIView, JsonApiViewMixin, ListAPIView, ListCreateAPIView
)

logger = logging.getLogger(__name__)


class JSONLDView(generics.RetrieveAPIView):
    parser_classes = [JSONLDParser, ActivityJSONParser]
    renderer_classes = [JSONLDRenderer, ActivityJSONRenderer]
    authentication_classes = [HTTPSignatureAuthentication]
    permission_classes = [ActivityPubPermission]
    serializer_class = ActivityPubSerializer

    queryset = ActivityPubModel.objects.filter(iri__isnull=True)

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance)

        status_code = status.HTTP_200_OK

        if isinstance(instance, Tombstone):
            if instance.also_known_as:
                return HttpResponseRedirect(instance.also_known_as, status=status.HTTP_301_MOVED_PERMANENTLY)

            status_code = status.HTTP_410_GONE

        return response.Response(serializer.data, status=status_code)


@app.task(
    autoretry_for=(Exception,), retry_backoff=True, retry_kwargs={'max_retries': 5},
)
def create_task(request, local_actor, tenant):
    with LocalTenant(tenant):
        serializer = ActivityPubSerializer(
            data=request.data, context={'request': request, 'local_actor': local_actor}
        )

        print(request.data['id'], request.auth)

        serializer.is_valid(raise_exception=True)

        try:
            serializer.save()
        except TypeError as e:
            print(f'Exception while saving to inbox: {e}')


class PickableRequest:
    pickled_fields = ['path', 'user', 'headers', 'auth', 'data']

    def __init__(self, request):
        for field in self.pickled_fields:
            setattr(self, field, getattr(request, field))


class InboxView(generics.CreateAPIView, JSONLDView):
    queryset = Inbox.objects.all()
    permission_classes = [InboxPermission]

    def get_serializer_context(self):
        return {
            'request': PickableRequest(self.request),
        }

    def create(self, request, *args, **kwargs):
        local_actor = self.queryset.get(**self.kwargs).actor_set.get()
        create_task.delay(PickableRequest(request), local_actor=local_actor, tenant=connection.tenant)
        return response.Response(status=status.HTTP_204_NO_CONTENT)


class OrganizationRelatedMixin:
    """
    Views on the ActivityPub data of the organization in the url.
    """
    @cached_property
    def organization(self):
        return get_object_or_404(Organization, pk=self.kwargs['organization_id'])


class OrganizationFollowMixin(OrganizationRelatedMixin, JsonApiViewMixin):
    """
    Follows from or to the organization in the url. Only the owner of the
    organization and staff have access.
    """
    model = Follow
    serializer_class = FollowSerializer
    permission_classes = (
        TenantConditionalOpenClose, IsAuthenticated, IsOrganizationOwnerOrStaff
    )


class FollowingList(OrganizationFollowMixin, ListCreateAPIView):
    """
    The organizations the organization follows.

    POST lets the organization follow an organization on another platform. The
    posted url is discovered with webfinger.
    """
    def get_queryset(self):
        return Follow.objects.filter(
            actor=adapter.sync(self.organization)
        ).order_by('-pk')

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['actor'] = adapter.sync(self.organization)
        return context


class FollowerList(OrganizationFollowMixin, ListAPIView):
    """
    The organizations that follow the organization.
    """
    def get_queryset(self):
        return Follow.objects.filter(
            object=adapter.sync(self.organization)
        ).order_by('-pk')


class AcceptFollower(OrganizationFollowMixin, CreateAPIView):
    """
    Accept a follow of the organization. The posted Accept references the follow.
    """
    model = Accept
    serializer_class = AcceptSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['actor'] = adapter.sync(self.organization)
        return context


class OrganizationImpactMeasurementList(OrganizationRelatedMixin, JsonApiViewMixin, ListAPIView):
    """
    The impact measurements attributed to an organization. Everyone that can see
    the organization can see them.
    """
    model = ImpactMeasurement
    serializer_class = ImpactMeasurementSerializer
    permission_classes = (TenantConditionalOpenClose, )

    def get_queryset(self):
        return ImpactMeasurement.objects.filter(
            attributed_to=adapter.sync(self.organization)
        ).prefetch_related('valuations').order_by('-published', '-pk')
