from django.db import models, connection
from django.utils.translation import gettext_lazy as _
from multiselectfield import MultiSelectField

from bluebottle.activities.models import Activity as BluebottleActivity
from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.models.actors import Actor, Organization, Person, Team
from bluebottle.activity_pub.models.base import ActivityPubModel
from bluebottle.activity_pub.models.events import SubEvent, Event
from bluebottle.activity_pub.tasks import publish_to_recipient
from bluebottle.activity_pub.utils import get_platform_actor
from bluebottle.fsm.state import TransitionNotPossible
from bluebottle.initiatives.models import InitiativePlatformSettings
from bluebottle.time_based.models import Registration
from bluebottle.utils.models import ChoiceItem, DjangoChoices
from bluebottle.activity_pub.messages import AdoptionCancelledNotification


class AdoptionTypeChoices(DjangoChoices):
    clone = ChoiceItem(
        'clone',
        _('Use received activities as template to create your own activities.')
    )
    link = ChoiceItem(
        'link',
        _('Show adopted activities as links to the partner platform.')
    )
    sync = ChoiceItem(
        'sync',
        _('Fully synced copy; Participants sync with source.')
    )


class ShortAdoptionTypeChoices(DjangoChoices):
    clone = ChoiceItem(
        'clone',
        _('Template')
    )
    link = ChoiceItem(
        'link',
        _('Link')
    )
    sync = ChoiceItem(
        'sync',
        _('Fully synced')
    )


class PublishModeChoices(DjangoChoices):
    manual = ChoiceItem(
        'manual',
        _('Choose which activities you want to share')
    )
    automatic = ChoiceItem(
        'automatic',
        _('Activities will be shared when they go live.')
    )


class Activity(ActivityPubModel):
    actor = models.ForeignKey('activity_pub.Actor', on_delete=models.CASCADE, related_name='activities')

    default_recipients = []

    def save(self, *args, **kwargs):
        if not getattr(self, 'actor_id', None):
            self.actor = get_platform_actor()

        created = not self.pk

        super().save(*args, **kwargs)

        if created and self.is_local:
            for recipient in self.default_recipients:
                if recipient:
                    Recipient.objects.create(
                        actor=recipient,
                        activity=self
                    )


class Recipient(models.Model):
    activity = models.ForeignKey('activity_pub.Activity', on_delete=models.CASCADE, related_name='recipients')
    actor = models.ForeignKey('activity_pub.Actor', on_delete=models.CASCADE, related_name='recipients')
    send = models.BooleanField(default=False)

    def save(self, *args, **kwargs):
        from bluebottle.activity_pub.models.transitions import Start, Finish, Cancel

        created = not self.pk
        super().save(*args, **kwargs)

        if created and not self.actor.is_local:
            publish_to_recipient.delay_on_commit(self, connection.tenant)

            if isinstance(self.activity, Create):
                for transition_cls in [Start, Finish, Cancel]:
                    for transition in transition_cls.objects.filter(
                        object=self.activity.object
                    ):
                        Recipient.objects.get_or_create(
                            actor=self.actor,
                            activity=transition
                        )

    def get_signing_actor(self):
        """
        Sign with the activity's actor only if it is an organization with an
        accepted follow to or from the recipient. Otherwise return None, so the
        client signs with the platform actor.

        The Follow itself is the exception: it cannot be accepted yet, so it is
        always signed by the organization that sends it.
        """
        actor = self.activity.actor

        if not isinstance(actor, Organization):
            return None

        if isinstance(self.activity, Follow):
            return actor

        follows = Follow.objects.filter(
            models.Q(actor=actor, object=self.actor) |
            models.Q(actor=self.actor, object=actor)
        )
        if Accept.objects.filter(object__in=follows).exists():
            return actor

        return None

    def publish(self):
        adapter.publish(self.activity, self.actor, actor=self.get_signing_actor())

        self.send = True
        self.save()

    class Meta:
        verbose_name = _("Recipient")
        verbose_name_plural = _("Recipients")
        unique_together = ('activity', 'actor')


class Follow(Activity):
    object = models.ForeignKey(
        'activity_pub.Actor',
        verbose_name=_("Partner"),
        on_delete=models.CASCADE
    )

    default_owner = models.ForeignKey(
        "members.Member",
        null=True,
        blank=True,
        verbose_name=_("Default activity owner"),
        help_text=_(
            "This user will be assigned as the activity manager for any activity "
            "cloned from a template. It can be left empty and no activity manager "
            "will be assigned by default."
        ),
        on_delete=models.SET_NULL,
    )

    automatic_adoption_activity_types = MultiSelectField(
        verbose_name=_("Automatically adopted these activity types"),
        max_length=300,
        choices=InitiativePlatformSettings.ACTIVITY_TYPES,
        null=True,
        blank=True,
        help_text=_("Selected activity types are automatically adopted when they are published."),
    )

    adoption_type = models.CharField(
        choices=AdoptionTypeChoices.choices,
        default=AdoptionTypeChoices.clone,
        verbose_name=_("Adoption type"),
        help_text=_("Select how a received activity should be adopted."),
    )

    publish_mode = models.CharField(
        choices=PublishModeChoices.choices,
        default=PublishModeChoices.manual,
        verbose_name=_("Publish mode"),
    )

    def follow(self, url, **kwargs):
        if not self.actor_id:
            self.actor = get_platform_actor()

        self.object = adapter.discover(url, actor=self.actor)

    class JSONAPIMeta:
        resource_name = 'activity-pub/follows'

    @property
    def default_recipients(self):
        yield self.object

    @property
    def shared_activities(self):
        if self.is_local:
            return Event.objects.filter(
                create__actor=self.object,
            )
        return Recipient.objects.filter(
            actor=self.actor,
            activity__create__isnull=False,
            send=True
        )

    @property
    def short_adoption_type(self):
        # `adoption_type` is stored on Follow and may contain legacy/unknown values.
        # The admin should never 500 because of an unexpected choice value.
        return ShortAdoptionTypeChoices.labels.get(
            self.adoption_type,
            str(self.adoption_type) if self.adoption_type is not None else ''
        )

    @property
    def adopted_activities(self):
        if self.is_local:
            return Event.objects.filter(
                create__actor=self.object,
            ).filter(
                models.Q(link__isnull=False) | models.Q(adopted__isnull=False)
            )
        return Accept.objects.filter(
            actor=self.actor,
        )

    @property
    def unpublished_activities(self):
        return BluebottleActivity.objects.filter(
            status__in=['open', 'succeeded', 'full', 'partially_funded', 'running'],
        ).exclude(
            activity_pub_model__create__recipients__actor=self.actor,
        )

    @property
    def unpublished_open_activities(self):
        return self.unpublished_activities.filter(
            status__in=['open', 'full', 'running'],
        )

    @property
    def unpublished_succeeded_activities(self):
        return self.unpublished_activities.filter(
            status__in=['succeeded', 'partially_funded'],
        )

    def save(self, *args, **kwargs):
        created = not bool(self.pk)

        if not hasattr(self, 'actor'):
            self.actor = get_platform_actor()

        super().save(*args, **kwargs)

        if not created:
            Update.objects.create(
                object=self
            )

    def __str__(self):
        try:
            platform_actor = get_platform_actor()
            if platform_actor and self.object_id == platform_actor.id:
                return str(self.actor)
            return str(self.object)
        except Actor.DoesNotExist:
            return "-"

    class Meta:
        verbose_name = _('Connection')
        verbose_name_plural = _('Connections')


class Follower(Follow):
    class Meta:
        proxy = True
        verbose_name = _('Consumer')
        verbose_name_plural = _('Consumers')


class Following(Follow):
    class Meta:
        proxy = True
        verbose_name = _('Supplier')
        verbose_name_plural = _('Suppliers')


class Accept(Activity):
    object = models.ForeignKey('activity_pub.ActivityPubModel', on_delete=models.CASCADE)

    @property
    def default_recipients(self):
        from bluebottle.activity_pub.models.joins import Join

        if isinstance(self.object, Follow):
            yield self.object.actor
        elif isinstance(self.object, Event):
            create = self.object.create_set.first()
            if create:
                yield create.actor
        elif isinstance(self.object, SubEvent):
            parent = self.object.parent
            create = parent.create_set.first() if parent else None
            if create:
                yield create.actor
        elif isinstance(self.object, Join) and self.object.platform:
            yield self.object.platform

    def save(self, *args, **kwargs):
        from bluebottle.activity_pub.models.joins import Join

        created = not self.pk
        super().save(*args, **kwargs)

        if created and not self.is_local and isinstance(self.object, Join):
            if self.object.object.adopted.team_activity == 'teams':
                user = self.object.actor.captain.origin
            else:
                user = self.object.actor.origin

            registration = Registration.objects.get(
                user=user, activity=self.object.object.adopted
            )
            try:
                registration.states.accept(save=True)
            except TransitionNotPossible:
                pass


class Reject(Activity):
    object = models.ForeignKey('activity_pub.ActivityPubModel', on_delete=models.CASCADE)

    @property
    def default_recipients(self):
        from bluebottle.activity_pub.models.joins import Join

        if isinstance(self.object, Join) and self.object.platform:
            yield self.object.platform
        elif isinstance(self.object, Event):
            create = self.object.create_set.first()
            if create:
                yield create.actor
        elif isinstance(self.object, SubEvent):
            parent = self.object.parent
            create = parent.create_set.first() if parent else None
            if create:
                yield create.actor

    def save(self, *args, **kwargs):
        from bluebottle.activity_pub.models.joins import Join

        created = not self.pk
        super().save(*args, **kwargs)

        if not created or self.is_local:
            return

        if isinstance(self.object, Join):
            if isinstance(self.object.actor, Team):
                registration = Registration.objects.get(
                    user=self.object.actor.captain.origin,
                    activity=self.object.object.adopted
                )
            else:
                registration = Registration.objects.get(
                    user=self.object.actor.origin, activity=self.object.object.adopted
                )
            registration.states.reject(save=True)
        elif isinstance(self.object, (Event, SubEvent)):
            was_adopted = Accept.objects.filter(actor=self.actor, object=self.object).exists()

            Accept.objects.filter(actor=self.actor, object=self.object).delete()

            if was_adopted and isinstance(self.object, Event):

                activity = self.object.origin
                if not activity or activity.status in ('cancelled', 'deleted', 'rejected'):
                    # The partner only followed a cancellation that started on this platform
                    return

                AdoptionCancelledNotification(
                    activity,
                    context={'partner_name': getattr(self.actor, 'name', None)}
                ).compose_and_send()


class Create(Activity):
    object = models.ForeignKey('activity_pub.ActivityPubModel', on_delete=models.CASCADE)

    def save(self, *args, **kwargs):
        from bluebottle.activity_pub.models.transitions import Start, Finish, Cancel
        created = not self.pk
        super().save(*args, **kwargs)

        if created and self.is_local:
            if self.object.origin:
                if (
                    self.object.origin.status in ('open', 'granted', ) and
                    not isinstance(self.object, SubEvent)
                ):
                    Start.objects.create(object=self.object)
                elif self.object.origin.status == 'succeeded':
                    Finish.objects.create(object=self.object)
                elif self.object.origin.status in ('cancelled', 'rejected', 'deleted', 'expired'):
                    Cancel.objects.create(object=self.object)
        elif not self.is_local:
            follow = Follow.objects.get(object=self.actor)

            if (
                (
                    isinstance(self.object, Event) and
                    self.object.activity_type.lower() in follow.automatic_adoption_activity_types and
                    self.object.activity_type.lower() in InitiativePlatformSettings.load().activity_types
                ) or
                isinstance(self.object, SubEvent)
            ):
                if follow.adoption_type == 'sync':
                    adapter.adopt(self.object)
                elif follow.adoption_type == 'link':
                    adapter.link(self.object)

    @property
    def followers(self):
        actor = get_platform_actor()
        followers = Follow.objects.filter(publish_mode='automatic', accept__actor=actor)
        return followers

    @property
    def default_recipients(self):
        if isinstance(self.object, SubEvent):
            return [recipient.actor for recipient in self.object.parent.create_set.get().recipients.all()]
        else:
            return [follower.actor for follower in self.followers]


class Update(Activity):
    object = models.ForeignKey(ActivityPubModel, on_delete=models.CASCADE)

    def save(self, *args, **kwargs):
        created = not self.pk
        super().save(*args, **kwargs)
        if created and not self.object.is_local:
            if hasattr(self.object, 'adopted') and self.object.adopted:
                adapter.adopt(self.object)
            elif hasattr(self.object, 'link') and self.object.link:
                adapter.link(self.object)

    @property
    def default_recipients(self):
        from bluebottle.activity_pub.models.joins import Join

        if isinstance(self.object, Follow):
            yield self.object.object

        elif isinstance(self.object, Event):
            for create in self.object.create_set.all():
                for recipient in create.recipients.all():
                    yield recipient.actor
        elif isinstance(self.object, SubEvent):
            parent = self.object.parent
            if parent:
                for create in parent.create_set.all():
                    for recipient in create.recipients.all():
                        yield recipient.actor

        elif isinstance(self.object, Organization):
            for follow in self.object.activities.instance_of(Follow):
                yield follow.object.actor

            for accept in self.object.activities.instance_of(Accept):
                yield accept.object.actor

        elif isinstance(self.object, Person):
            recipients = set()
            for join in self.object.activities.all().instance_of(Join):
                for recipient in join.recipients.all():
                    recipients.add(recipient.actor)

            for join in Join.objects.filter(actor__team__captain=self.object):
                recipients.add(join.object.source)

            for recipient in recipients:
                yield recipient
        else:
            raise TypeError(f'Cannot create Update for {self.object}')


class Move(Activity):
    object = models.ForeignKey('activity_pub.ActivityPubModel', on_delete=models.CASCADE)
    target = models.ForeignKey('activity_pub.ActivityPubModel', on_delete=models.CASCADE)

    @property
    def default_recipients(self):
        for follow in Follow.objects.all():
            yield follow.actor

    def save(self, *args, **kwargs):
        creating = self._state.adding

        super().save(*args, **kwargs)

        if not self.is_local and creating:
            __import__('ipdb').set_trace()
