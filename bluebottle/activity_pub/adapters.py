from bluebottle.activity_pub.serializers import (
    ActivityPubSerializer, FederatedObjectSerializer
)
from bluebottle.fsm.state import TransitionNotPossible
from bluebottle.webfinger.client import client as webfinger_client


class JSONLDAdapter():
    def discover(self, url, actor=None):
        from bluebottle.activity_pub.clients import client
        discovered_url = webfinger_client.get(url)
        data = client.fetch(discovered_url, actor=actor)

        serializer = ActivityPubSerializer(data=data)
        serializer.is_valid(raise_exception=True)

        return serializer.save()

    def publish(self, event, recipient, actor=None):
        data = ActivityPubSerializer().to_representation(event)
        from bluebottle.activity_pub.clients import client

        client.post(recipient.inbox.iri, data=data, actor=actor)

    def adopt(self, instance, **kwargs):
        serializer = FederatedObjectSerializer(
            data=ActivityPubSerializer(instance=instance).data
        )
        if getattr(instance, 'adopted', None):
            serializer.instance = instance.adopted

        serializer.is_valid(raise_exception=True)
        result = serializer.save(**kwargs)

        if hasattr(instance, 'adopted'):
            instance.adopted = result

        self.perform_retro_active_transitions(instance)

        return result

    def perform_retro_active_transitions(self, instance):
        from bluebottle.activity_pub.models import Transition

        try:
            # Re-run all transitions that might have happened before the model was adopted
            for transition in Transition.objects.filter(object=instance, transitioned=False):
                if not transition.is_local:
                    transition.transition()
                    transition.transitioned = True
                    transition.save()
        except (ValueError, TransitionNotPossible):
            pass

    def link(self, instance, **kwargs):
        from bluebottle.activity_links.serializers import LinkedActivitySerializer

        serializer = LinkedActivitySerializer(
            data=ActivityPubSerializer(instance=instance).data,
            instance=instance.link
        )
        serializer.is_valid(raise_exception=True)
        result = serializer.save(**kwargs)

        self.perform_retro_active_transitions(instance)

        return result

    def sync(self, model):
        serializer = ActivityPubSerializer(
            data=FederatedObjectSerializer(model).data,
            origin=model
        )
        serializer.is_valid(raise_exception=True)
        return serializer.save()


adapter = JSONLDAdapter()
