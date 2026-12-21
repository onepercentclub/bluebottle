from django.core.exceptions import ObjectDoesNotExist
from django.utils.translation import gettext_lazy as _

from bluebottle.activity_links.models import LinkedActivity
from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.models import (
    Accept, Follow, Lock, Start, Cancel, Delete, Finish, Leave, Remove,
    Event, Join, Reject, Create, Update
)
from bluebottle.activity_pub.utils import get_platform_actor
from bluebottle.fsm.effects import Effect
from bluebottle.time_based.models import PeriodicParticipant


class CreateEffect(Effect):
    """
    Publish the activity to the followers of the actor through GoodUp Connect
    """

    display = True
    template = 'admin/activity_pub/create_effect.html'

    def post_save(self, **kwargs):
        adapter.sync(self.instance)

    @property
    def followers(self):
        actor = get_platform_actor()
        followers = Follow.objects.filter(publish_mode='automatic', accept__actor=actor)
        return followers

    @property
    def is_open(self):
        return not self.instance.segments.filter(closed=True).exists()

    @property
    def is_valid(self):
        return self.is_open and self.followers.exists()

    def __str__(self):
        return str(_('Publish activity to followers'))


class SyncRelatedEvent(Effect):
    """
    Publish the related activity to the followers of the actor through GoodUp Connect
    """

    display = True
    template = 'admin/activity_pub/create_effect.html'

    def post_save(self, **kwargs):
        event = adapter.sync(self.instance.activity)

        Update.objects.create(
            actor=get_platform_actor(),
            object=event
        )

    @property
    def is_valid(self):
        return hasattr(self.instance.activity, 'activity_pub_model')

    def __str__(self):
        return str(_('Publish activity to followers'))


class SyncEffect(Effect):
    """
    Publish the activity to the followers of the actor through GoodUp Connect
    """

    display = True
    template = 'admin/activity_pub/create_effect.html'

    def post_save(self, **kwargs):
        if not hasattr(self.instance, 'activity_pub_model'):
            activity = Create
        else:
            activity = Update

        adapter.sync(self.instance)

        activity.objects.create(
            actor=get_platform_actor(),
            object=self.instance.activity_pub_model
        )

    @property
    def is_valid(self):
        return hasattr(self.instance, 'activity_pub_model')

    def __str__(self):
        return str(_('Publish activity to followers'))


class SyncSlotEffect(SyncEffect):
    @property
    def is_valid(self):
        return (
            hasattr(self.instance.activity, 'activity_pub_model') and
            self.instance.is_activity_pub_publishable
        )


class PublishAdoptionEffect(Effect):
    """
    Announce that the activity has been adopted through GoodUp Connect.
    """
    display = True
    template = 'admin/activity_pub/publish_adoption_effect.html'

    def get_event(self):
        if isinstance(self.instance, LinkedActivity):
            try:
                return self.instance.origin
            except (AttributeError, ObjectDoesNotExist):
                return self.instance.event
        try:
            return self.instance.origin
        except (AttributeError, ObjectDoesNotExist):
            return None

    def post_save(self, **kwargs):
        event = self.get_event()
        actor = get_platform_actor()
        Accept.objects.create(actor=actor, object=event)

        Start.objects.filter(object=event, transitioned=False).update(transitioned=True)

    @property
    def is_valid(self):
        return bool(self.get_event()) and get_platform_actor() is not None

    def __str__(self):
        return str(_('Publish that the activity has been adopted'))


class UnpublishAdoptionEffect(Effect):
    """
    Announce that an adopted activity or slot is no longer adopted.
    """
    display = True
    template = 'admin/activity_pub/unpublish_adoption_effect.html'

    def get_event(self):
        if isinstance(self.instance, LinkedActivity):
            try:
                return self.instance.origin
            except (AttributeError, ObjectDoesNotExist):
                return self.instance.event
        try:
            return self.instance.origin
        except (AttributeError, ObjectDoesNotExist):
            return None

    def post_save(self, **kwargs):
        event = self.get_event()
        actor = get_platform_actor()
        Accept.objects.filter(actor=actor, object=event).delete()
        Reject.objects.create(actor=actor, object=event)

    @property
    def is_valid(self):
        return bool(self.get_event()) and get_platform_actor() is not None

    def __str__(self):
        return str(_('Notify source platform that adoption ended'))


class UpdateEventEffect(Effect):
    display = True
    template = 'admin/activity_pub/update_event_effect.html'

    def post_save(self, **kwargs):
        event = Event.sync(self.instance)

        Update.objects.create(
            actor=get_platform_actor(),
            object=event
        )

    @property
    def is_valid(self):
        return (
            hasattr(self.instance, 'activity_pub_model') and
            self.instance.activity_pub_model.is_local and
            get_platform_actor() is not None
        )

    def __str__(self):
        return str(_('Notify subscribers of the changes'))


class CancelEffect(Effect):
    template = 'admin/activity_pub/cancel_effect.html'

    def post_save(self, **kwargs):
        Cancel.objects.create(
            object=self.instance.activity_pub_model
        )

    @property
    def is_valid(self):
        return (
            hasattr(self.instance, 'activity_pub_model') and
            self.instance.activity_pub_model.is_local and
            get_platform_actor() is not None
        )

    def __str__(self):
        return str(_('Notify subscribers of the cancelation'))


class StartEffect(Effect):
    template = 'admin/activity_pub/start_effect.html'

    def post_save(self, **kwargs):
        Start.objects.create(
            object=self.instance.activity_pub_model
        )

    @property
    def is_valid(self):
        return (
            hasattr(self.instance, 'activity_pub_model') and
            self.instance.activity_pub_model.is_local and
            get_platform_actor() is not None
        )

    def __str__(self):
        return str(_('Notify subscribers of the start of an activity'))


class FinishEffect(Effect):
    template = 'admin/activity_pub/finish_effect.html'

    def post_save(self, **kwargs):
        Finish.objects.create(
            object=self.instance.activity_pub_model
        )

    @property
    def is_valid(self):
        return (
            hasattr(self.instance, 'activity_pub_model') and
            self.instance.activity_pub_model.is_local and
            get_platform_actor() is not None
        )

    def __str__(self):
        return str(_('Notify subscribers of the end'))


class LockEffect(Effect):
    template = 'admin/activity_pub/lock_effect.html'

    def post_save(self, **kwargs):
        Lock.objects.create(
            object=self.instance.activity_pub_model
        )

    @property
    def is_valid(self):
        return (
            hasattr(self.instance, 'activity_pub_model') and
            self.instance.activity_pub_model.is_local and
            get_platform_actor() is not None
        )

    def __str__(self):
        return str(_('Notify subscribers of the lock'))


class DeletedEffect(Effect):
    template = 'admin/activity_pub/delete_effect.html'

    def post_save(self, **kwargs):
        Delete.objects.create(
            object=self.instance.activity_pub_model
        )

    @property
    def is_valid(self):
        return (
            hasattr(self.instance, 'activity_pub_model') and
            self.instance.activity_pub_model.is_local and
            get_platform_actor() is not None
        )

    def __str__(self):
        return str(_('Notify subscribers of the deletion'))


def activity_is_synced(effect):
    """Contributor's activity has an origin (synced from another platform)."""
    return getattr(effect.instance.activity, 'origin', None) is not None


def contributor_is_local(effect):
    return effect.instance.remote_user is None


def can_send_leave(effect):
    return activity_is_synced(effect)


class SendJoinEffect(Effect):
    """
    Send a Join activity to the source platform when a user joins a synced deed.
    """
    template = 'admin/activity_pub/send_join_effect.html'
    conditions = [activity_is_synced, contributor_is_local]

    def post_save(self, **kwargs):
        Join.objects.create(
            actor=adapter.sync(self.instance.user),
            object=self.instance.activity.origin,
            motivation=getattr(self.instance, 'answer', None)
        )

    @property
    def is_valid(self):
        return not self.options.get('local') and super().is_valid

    def __str__(self):
        return str(_('Notify source platform of join'))


class SendSupplierJoinEffect(Effect):
    """
    Send a Join activity to the consumer platform when a user is added to the activity again.
    """
    template = 'admin/activity_pub/send_join_effect.html'

    def post_save(self, **kwargs):
        Join.objects.create(
            actor=self.instance.remote_user.origin,
            object=self.instance.activity.activity_pub_model,
        )

    @property
    def is_valid(self):
        return (
            not self.options.get('local') and
            hasattr(self.instance.activity, 'activity_pub_model') and
            self.instance.remote_user is not None
        )

    def __str__(self):
        return str(_('Notify source platform of join'))


class SendJoinSlotEffect(Effect):
    """
    Send a Join activity to the source platform when a user joins a synced deed.
    """
    template = 'admin/activity_pub/send_join_effect.html'

    def post_save(self, **kwargs):
        if self.instance.slot:
            Join.objects.create(
                actor=self.instance.remote_user.origin,
                object=adapter.sync(self.instance.slot)
            )

    @property
    def is_valid(self):
        return (
            not self.options.get('local') and
            self.instance.remote_user is not None
        )

    def __str__(self):
        return str(_('Notify source platform of join'))


class SendSupplierJoinSlotEffect(Effect):
    """
    Send a Join activity to the source platform when a user joins a synced deed.
    """
    template = 'admin/activity_pub/send_join_effect.html'

    def post_save(self, **kwargs):
        if self.instance.slot:
            Join.objects.create(
                actor=self.instance.user.activity_pub_model,
                object=self.instance.slot.origin
            )

    @property
    def is_valid(self):
        return (
            not self.options.get('local') and
            hasattr(self.instance.activity, 'origin')
        )

    def __str__(self):
        return str(_('Notify source platform of join'))


class SendJoinTeamSlotEffect(SendJoinSlotEffect):
    """
    Send a Join activity to the source platform when a user is schedule for a team slot.
    """
    template = 'admin/activity_pub/send_join_effect.html'

    def post_save(self, **kwargs):
        Join.objects.create(
            actor=self.instance.team.origin,
            object=adapter.sync(self.instance)
        )

    @property
    def is_valid(self):
        return self.instance.team.remote_user is not None

    def __str__(self):
        return str(_('Notify source platform of join'))


class SendJoinDateSlotEffect(Effect):
    """
    Send a Join activity to the source platform when a user joins a synced deed.
    """
    template = 'admin/activity_pub/send_join_effect.html'

    def post_save(self, **kwargs):
        actor = adapter.sync(self.instance.user)

        Join.objects.create(
            actor=actor,
            object=self.instance.slot.origin
        )

    @property
    def is_valid(self):
        return (
            not self.options.get('local') and
            self.instance.remote_user is None and
            self.instance.slot and
            hasattr(self.instance.slot, 'origin')
        )

    def __str__(self):
        return str(_('Notify source platform of join'))


class SendSupplierJoinDateSlotEffect(Effect):
    """
    Send a Join activity to the source platform when a user joins a synced deed.
    """
    template = 'admin/activity_pub/send_join_effect.html'

    def post_save(self, **kwargs):
        if self.instance.slot:
            Join.objects.create(
                actor=self.instance.remote_user.origin,
                object=self.instance.slot.activity_pub_model
            )

    @property
    def is_valid(self):
        return (
            not self.options.get('local') and
            self.instance.remote_user is not None
            and hasattr(self.instance.activity, 'activity_pub_model')
        )

    def __str__(self):
        return str(_('Notify source platform of join'))


class SendLeaveEffect(Effect):
    """
    Send a Leave activity to the source platform when a user leaves an activity
    """
    template = 'admin/activity_pub/send_leave_effect.html'
    conditions = [can_send_leave]

    def post_save(self, **kwargs):
        if (
            hasattr(self.instance, 'slot') and self.instance.slot and
            # Periodic slots are not synced as sub events; the leave applies to the registration
            not isinstance(self.instance, PeriodicParticipant)
        ):
            activity = self.instance.slot
        else:
            activity = self.instance.activity

        Leave.objects.create(
            actor=self.instance.user.activity_pub_model,
            object=activity.origin,
        )

    def __str__(self):
        return str(_('Notify source platform of leave'))


class SendRemoveEffect(Effect):
    """
    Send a remove activity to the other platform when a user is removed an activity
    """
    template = 'admin/activity_pub/send_remove_effect.html'

    def post_save(self, **kwargs):
        activity = (
            self.instance.slot
            if hasattr(self.instance, 'slot') and self.instance.slot else
            self.instance.activity
        )
        if self.instance.remote_user:
            actor = self.instance.remote_user.origin
            object = adapter.sync(activity)
        else:
            actor = self.instance.user.activity_pub_model
            object = activity.origin

        Remove.objects.create(actor=actor, object=object)

    @property
    def is_valid(self):
        return (
            not self.options.get('local') and
            (self.instance.remote_user is not None or hasattr(self.instance.activity, 'origin'))
        )

    def __str__(self):
        return str(_('Notify source platform of remove'))


class SendRemoveTeamEffect(SendRemoveEffect):
    """
    Send a remove activity to the other platform when a user is removed an activity
    """
    template = 'admin/activity_pub/send_remove_effect.html'

    def post_save(self, **kwargs):
        if self.instance.remote_user:
            actor = self.instance.origin
            object = self.instance.activity.activity_pub_model
        else:
            actor = self.instance.activity_pub_model
            object = self.instance.activity.origin

        Remove.objects.create(actor=actor, object=object)


def team_activity_is_synced(effect):
    return getattr(effect.instance.activity, 'origin', None) is not None


def team_captain_is_local(effect):
    return effect.instance.remote_user is None and effect.instance.user is not None


def team_member_is_local(effect):
    return effect.instance.remote_user is None and effect.instance.user is not None


def team_member_is_not_captain(effect):
    return not effect.instance.is_captain


def team_member_activity_is_synced(effect):
    return getattr(effect.instance.team.activity, 'origin', None) is not None


class SendTeamJoinEffect(Effect):
    """
    Sync team registration as a Join (with nested Team) to the supplier.
    """
    template = 'admin/activity_pub/send_join_effect.html'

    def post_save(self, **kwargs):
        Join.objects.create(
            actor=adapter.sync(self.instance),
            object=self.instance.activity.origin,
            motivation=self.instance.registration.answer
        )

    def __str__(self):
        return str(_('Notify source platform of team join'))

    @property
    def is_valid(self):
        return (
            not self.options.get('local') and
            getattr(self.instance.activity, 'origin', None) and
            self.instance.remote_user is None and
            self.instance.user is not None
        )


class SendSupplierTeamJoinEffect(Effect):
    """
    Sync team registration as a Join (with nested Team) to the consumer.
    """
    template = 'admin/activity_pub/send_join_effect.html'
    conditions = [team_activity_is_synced, team_captain_is_local]

    def post_save(self, **kwargs):
        Join.objects.create(
            actor=self.instance.origin,
            object=self.instance.activity.activity_pub_model,
        )

    def __str__(self):
        return str(_('Notify source platform of team join'))

    @property
    def is_valid(self):
        return (
            not self.options.get('local') and
            getattr(self.instance.activity, 'activity_pub_model', None) and
            self.instance.user is None
        )


class SendTeamMemberJoinEffect(Effect):
    """
    Sync a TeamMember as an Add activity to the supplier.
    """
    template = 'admin/activity_pub/send_join_effect.html'

    def post_save(self, **kwargs):
        Join.objects.create(
            actor=adapter.sync(self.instance.user),
            object=self.instance.team.activity_pub_model
        )

    def __str__(self):
        return str(_('Notify source platform of team member add'))

    @property
    def team_rejoins(self):
        """
        Whether the member transitions because its whole team is re-added or rejoins. The Join
        for the team already brings its members back on the other platform, so a Join per
        member would be redundant.
        """
        from bluebottle.time_based.states.teams import TeamStateMachine

        transitions = getattr(self.instance.team, '_transitions', [])
        return TeamStateMachine.readd in transitions or TeamStateMachine.rejoin in transitions

    @property
    def is_valid(self):
        return (
            not self.options.get('local') and
            self.instance.remote_user is None and
            self.instance.user is not None and
            not self.instance.is_captain and
            getattr(self.instance.team.activity, 'origin', None) is not None and
            not self.team_rejoins
        )


class SendTeamLeaveEffect(Effect):
    """
    Captain withdraws the whole team — Leave the Event Join.
    """
    template = 'admin/activity_pub/send_leave_effect.html'
    conditions = [team_activity_is_synced, team_captain_is_local]

    def post_save(self, **kwargs):
        Leave.objects.create(
            actor=self.instance.activity_pub_model,
            object=self.instance.activity.origin,
        )

    def __str__(self):
        return str(_('Notify source platform of team leave'))


class SendTeamMemberLeaveEffect(Effect):
    """
    Member leaves a team — Leave targeting the Team object.
    """
    template = 'admin/activity_pub/send_leave_effect.html'
    conditions = [team_member_activity_is_synced, team_member_is_local]

    def post_save(self, **kwargs):
        team = self.instance.team
        if hasattr(team, 'origin') and team.origin:
            target = team.origin
        elif hasattr(team, 'activity_pub_model'):
            target = team.activity_pub_model
        else:
            return

        Leave.objects.create(
            actor=self.instance.user.activity_pub_model,
            object=target,
        )

    def __str__(self):
        return str(_('Notify source platform of team member leave'))


class SendTeamMemberRemoveEffect(Effect):
    """
    Member is removed from a team — Remove targeting the Team object.
    """
    template = 'admin/activity_pub/send_remove_effect.html'

    def has_target(self):
        return self.target is not None

    def transition_is_not_local(self):
        return not self.options.get('local')

    @property
    def target(self):
        team = self.instance.team
        if hasattr(team, 'origin') and team.origin:
            return team.origin
        elif hasattr(team, 'activity_pub_model'):
            return team.activity_pub_model

    @property
    def actor(self):
        if self.instance.remote_user:
            return self.instance.remote_user.origin
        else:
            return adapter.sync(self.instance.user)

    conditions = [has_target, transition_is_not_local]

    def post_save(self, **kwargs):
        Remove.objects.create(
            actor=self.actor,
            object=self.target,
        )

    def __str__(self):
        return str(_('Notify source platform of team member remove'))


def participant_is_not_local(effect):
    return effect.instance.remote_user is not None


def remote_user_has_origin(effect):
    remote_user = effect.instance.remote_user
    if remote_user is None:
        return False
    try:
        return remote_user.origin is not None
    except ObjectDoesNotExist:
        return False
    except AttributeError:
        return False


class SendAcceptEffect(Effect):
    """
    Send a Accept activity to the consumer platform when a user is accepted.
    """
    template = 'admin/activity_pub/send_accept_effect.html'
    conditions = [participant_is_not_local, remote_user_has_origin]

    def post_save(self, **kwargs):
        if self.instance.activity.team_activity == 'teams':
            join = Join.objects.filter(
                actor__team__captain=self.instance.remote_user.origin,
                object=self.instance.activity.activity_pub_model
            ).latest('pk')
        else:
            join = Join.objects.filter(
                actor=self.instance.remote_user.origin,
                object=self.instance.activity.activity_pub_model
            ).latest('pk')
        Accept.objects.create(
            actor=get_platform_actor(),
            object=join
        )

    def __str__(self):
        return str(_('Notify consumer platform of acceptance'))


class SendRejectEffect(Effect):
    """
    Send a Reject activity to the consumer platform when a user is rejected.
    """
    template = 'admin/activity_pub/send_reject_effect.html'
    conditions = [participant_is_not_local, remote_user_has_origin]

    def post_save(self, **kwargs):
        if self.instance.activity.team_activity == 'teams':
            join = Join.objects.filter(
                actor__team__captain=self.instance.remote_user.origin,
                object=self.instance.activity.activity_pub_model
            ).latest('pk')
        else:
            join = Join.objects.filter(
                actor=self.instance.remote_user.origin,
                object=self.instance.activity.activity_pub_model
            ).latest('pk')

        Reject.objects.create(
            actor=get_platform_actor(),
            object=join
        )

    def __str__(self):
        return str(_('Notify consumer platform of rejection'))
