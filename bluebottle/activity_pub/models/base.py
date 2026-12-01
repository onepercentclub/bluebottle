from urllib.parse import urlparse

import inflection

from django.contrib.contenttypes.models import ContentType
from django.db import models, connection
from django.urls import reverse, resolve
from django.utils.translation import gettext_lazy as _

from polymorphic.models import PolymorphicManager, PolymorphicModel

from bluebottle.activity_pub.utils import is_local
from bluebottle.files.models import Image as BluebottleImage


class ActivityPubManager(PolymorphicManager):
    def get_queryset(self):
        qs = self.queryset_class(self.model, using=self._db, hints=self._hints)
        return qs

    def from_iri(self, iri):
        if iri:
            if is_local(iri):
                resolved = resolve(urlparse(iri).path)
                return self.filter(pk=resolved.kwargs['pk']).first()
            else:
                return self.filter(iri=iri).first()


class ActivityPubModel(PolymorphicModel):
    def __init__(self, *args, **kwargs):
        ContentType.objects.clear_cache()
        super().__init__(*args, **kwargs)

    iri = models.URLField(null=True, unique=True)

    objects = ActivityPubManager()

    @property
    def is_local(self):
        return self.iri is None

    @property
    def pub_url(self):
        if self.iri:
            return self.iri
        else:
            model_name = self.__class__.__name__
            return connection.tenant.build_absolute_url(
                reverse(
                    'json-ld:resource',
                    args=(
                        inflection.dasherize(inflection.underscore(model_name)),
                        str(self.pk),
                    )
                )
            )

    class Meta:
        verbose_name = _("GoodUp Connect object")
        verbose_name_plural = _("GoodUp Connect objects")

    def delete(self, using=None, keep_parents=False, also_known_as=None):
        """
        Instead of removing the object, replace it with a TombuStone that keeps the same pk.

        All subclass rows (e.g. DoGoodEvent -> Event) are deleted using keep_parents=True,
        so only the ActivityPubModel row remains. That row is then turned into a TombuStone.
        """
        if not keep_parents and self.is_local and not isinstance(self, Tombstone):
            parents = [
                parent.objects.non_polymorphic().get(pk=self.pk) for parent in self._meta.get_parent_list()
            ]

            if also_known_as:
                for relation in self._meta.related_objects:
                    relation.related_model._base_manager.filter(
                        **{relation.field.name: self}
                    ).update(**{relation.field.name: also_known_as})

            Tombstone.objects.create(
                activitypubmodel_ptr=self,
                former_type=self.__class__.__name__,
                also_known_as=also_known_as.pub_url
            )

            result = super().delete(using=using, keep_parents=True)

            for parent in parents:
                if type(parent) is ActivityPubModel:
                    # We keep the ActivityPubModel but set its content type
                    parent.polymorphic_ctype = ContentType.objects.get_for_model(Tombstone)
                    parent.save()
                else:
                    # Submodel are deleted.
                    parent.delete(using=using, keep_parents=True)

            return result
        else:
            return super().delete(using=using, keep_parents=keep_parents)


class Tombstone(ActivityPubModel):
    former_type = models.CharField(max_length=200)
    also_known_as = models.URLField(null=True)

    class Meta:
        verbose_name = _("Tombustone")
        verbose_name_plural = _("Tombstones")


class Image(ActivityPubModel):
    name = models.CharField(max_length=1000, null=True)
    url = models.URLField(null=True)

    origin = models.OneToOneField(
        BluebottleImage,
        null=True,
        on_delete=models.CASCADE,
        related_name='activity_pub_model'
    )

    adopted = models.OneToOneField(
        BluebottleImage,
        null=True,
        on_delete=models.CASCADE,
        related_name='origin'
    )
