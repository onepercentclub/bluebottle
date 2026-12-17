import logging

from django.db import connection
from rest_framework import generics, status, response

from bluebottle.activity_pub.authentication import HTTPSignatureAuthentication
from bluebottle.activity_pub.models import (
    ActivityPubModel, Inbox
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

    def get_queryset(self):
        return self.queryset.filter(
            polymorphic_ctype__model=self.kwargs['type'].replace('-', '')
        )


@app.task(
    autoretry_for=(Exception,), retry_backoff=True, retry_kwargs={'max_retries': 5},
)
def create_task(request, local_actor, tenant):
    with LocalTenant(tenant):
        serializer = ActivityPubSerializer(
            data=request.data, context={'request': request, 'local_actor': local_actor}
        )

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
        __import__('ipdb').set_trace()
        return {
            'request': PickableRequest(self.request),
        }

    def create(self, request, *args, **kwargs):
        local_actor = self.queryset.get(**self.kwargs).actor_set.get()
        create_task.delay(PickableRequest(request), local_actor=local_actor, tenant=connection.tenant)
        return response.Response(status=status.HTTP_204_NO_CONTENT)
