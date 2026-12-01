from dateutil.relativedelta import relativedelta
from django.utils.timezone import now
from django.utils.translation import gettext as _

from bluebottle.fsm.effects import Effect
from bluebottle.time_based.models import PeriodicSlot, DateRegistration


class CreateParticipantEffect(Effect):
    title = _('Create participant for this registration')
    template = 'admin/create_participant.html'

    def post_save(self, **kwargs):
        self.instance.participants.create(
            activity=self.instance.activity,
            user=self.instance.user,
            remote_user=self.instance.remote_user,
            registration=self.instance,
        )

    @property
    def is_valid(self):
        if not self.instance.user_id:
            return not self.instance.pk or not self.instance.participants.exists()
        return not self.instance.activity.participants.filter(
            user_id=self.instance.user_id
        ).exists()


class CreateSlotParticipantEffect(Effect):
    title = _('Create slot participant for this registration')
    template = 'admin/create_participant.html'

    def post_save(self, **kwargs):
        if self.instance.activity.slots.count() == 1:
            slot = self.instance.activity.slots.first()
            if not slot.participants.filter(user=self.instance.user).exists():
                self.instance.participants.create(
                    activity=self.instance.activity,
                    user=self.instance.user,
                    slot=slot,
                    registration=self.instance,
                )

    def is_valid(self):
        return not self.instance.activity.slots.count() == 1


class CreateTeamMemberParticipantEffect(Effect):
    title = _('Create participant for this team member')
    template = 'admin/create_participant.html'

    def post_save(self, **kwargs):
        team_captain = self.instance.team.participants.first()
        self.instance.participants.create(
            activity=self.instance.activity,
            user=self.instance.user,
            slot=team_captain.slot,
            registration=self.instance,
        )

    def is_valid(self):
        return not self.instance.participants.exists()


class CreateInitialPeriodicParticipantEffect(Effect):
    title = _("Create initial periodic participant for this registration")
    template = "admin/create_participant.html"

    def post_save(self, **kwargs):
        self.instance.participants.create(
            activity=self.instance.activity,
            user=self.instance.user,
            remote_user=self.instance.remote_user,
            registration=self.instance,
            slot=None if self.instance.activity.review else self.instance.activity.slots.last()
        )

    @property
    def is_valid(self):
        return not len(self.instance.participants) and not hasattr(self.instance.activity, 'origin')


class AdjustInitialPeriodicParticipantEffect(Effect):
    title = _("Adjust initial periodic participant and connect to slot")
    template = "admin/adjust_participant.html"

    def post_save(self, **kwargs):
        activity = self.instance.activity
        slot = activity.slots.last()
        if not slot:
            slot = PeriodicSlot.objects.create(
                activity=activity,
                start=now(),
                end=now() + relativedelta(**{activity.period: 1}),
                status='running',
                duration=activity.duration
            )
        participant = self.instance.participants.first()
        if participant:
            participant.slot = slot
            participant.save()
            participant.contributions.update(start=slot.start)
        else:
            self.instance.participants.create(
                activity=activity,
                user=self.instance.user,
                slot=slot,
                registration=self.instance,
            )

    @property
    def is_valid(self):
        return (
            not any(participant.slot_id for participant in self.instance.participants) and
            not hasattr(self.instance.activity, 'origin')
        )


class DeleteRegistrationEffect(Effect):

    title = _('Delete registration if it no longer has participants')
    template = 'admin/delete_registration.html'

    def post_save(self, **kwargs):
        try:
            registration = self.instance.registration
            if not registration.participants.exists():
                registration.delete()
        except DateRegistration.DoesNotExist:
            pass

    def is_valid(self):
        if not self.instance.registration_id:
            return False
        registration = self.instance.registration
        return not registration.participants.exists()


class RemovePeriodicParticipantsEffect(Effect):

    title = _('Remove the participants of this registration on unfinished slots')
    template = 'admin/remove_periodic_participants.html'

    def pre_save(self, **kwargs):
        for participant in self.instance.unfinished_participants.filter(
            status__in=['new', 'accepted', 'succeeded'],
        ):
            participant.states.auto_remove()
            participant.execute_triggers(**self.options)
            participant.save()
