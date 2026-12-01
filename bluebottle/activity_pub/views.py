import logging

from django.db import connection
from django.http import Http404
from parler.admin import HttpResponseRedirect
from rest_framework import generics, status, response

from bluebottle.activity_pub.authentication import HTTPSignatureAuthentication
from bluebottle.activity_pub.models import (
    ActivityPubModel, Inbox, Tombstone
)
from bluebottle.activity_pub.parsers import JSONLDParser
from bluebottle.activity_pub.permissions import InboxPermission, ActivityPubPermission
from bluebottle.activity_pub.renderers import JSONLDRenderer
from bluebottle.activity_pub.serializers.base import ActivityPubSerializer
from bluebottle.celery import app
from bluebottle.clients.utils import LocalTenant

logger = logging.getLogger(__name__)


class JSONLDView(generics.RetrieveAPIView):
    parser_classes = [JSONLDParser]
    renderer_classes = [JSONLDRenderer]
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
def create_task(request, tenant):
    with LocalTenant(tenant):
        serializer = ActivityPubSerializer(
            data=request.data, context={'request': request}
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
        return {'request': PickableRequest(self.request)}

    def create(self, request, *args, **kwargs):
        create_task.delay(PickableRequest(request), connection.tenant)
        return response.Response(status=status.HTTP_204_NO_CONTENT)
