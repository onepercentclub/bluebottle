from datetime import timedelta

from django.utils.timezone import now

from bluebottle.test.utils import BluebottleTestCase
from bluebottle.time_based.tests.factories import (
    DateActivityFactory, DateActivitySlotFactory, PeriodicActivityFactory,
    ScheduleActivityFactory, TeamFactory, TeamMemberFactory,
)


class DeadlineActivityModelTestCase(BluebottleTestCase):
    def test_registration_deadline_validation_empty(self):
        activity = PeriodicActivityFactory.create(
            start=None,
            deadline=None,
            registration_deadline=None
        )

        self.assertEqual(list(activity.errors), [])

    def test_registration_deadline_validation_no_start_or_deadline(self):
        activity = PeriodicActivityFactory.create(
            start=None,
            deadline=None,
            registration_deadline=now() + timedelta(days=10)
        )

        self.assertEqual(list(activity.errors), [])

    def test_registration_deadline_validation_after_deadline(self):
        activity = PeriodicActivityFactory.create(
            start=None,
            deadline=now() + timedelta(days=5),
            registration_deadline=now() + timedelta(days=10)
        )

        self.assertEqual(len(list(activity.errors)), 1)
        self.assertEqual(list(activity.errors)[0].field, 'registration_deadline')

    def test_registration_deadline_validation_before_both(self):
        activity = PeriodicActivityFactory.create(
            start=now() + timedelta(days=10),
            deadline=now() + timedelta(days=10),
            registration_deadline=now() + timedelta(days=5)
        )

        self.assertEqual(list(activity.errors), [])


class DateActivityModelTestCase(BluebottleTestCase):

    def setUp(self):
        self.activity = DateActivityFactory.create(
            slots=[]
        )
        self.slotA = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() + timedelta(days=10)
        )
        self.slotB = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() + timedelta(days=3)
        )
        self.slotC = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() + timedelta(days=4)
        )
        self.slotD = DateActivitySlotFactory.create(
            activity=self.activity,
            start=None
        )

    def test_slot_sequence(self):
        self.assertEqual(self.slotA.sequence, 3)
        self.assertEqual(self.slotB.sequence, 1)
        self.assertEqual(self.slotC.sequence, 2)
        self.assertEqual(self.slotD.sequence, 4)

        self.assertEqual(str(self.slotA), 'Slot 3')
        self.assertEqual(str(self.slotB), 'Slot 1')
        self.assertEqual(str(self.slotC), 'Slot 2')
        self.assertEqual(str(self.slotD), 'Slot 4')

    def test_slot_sequence_change_dates(self):
        self.slotD.start = now() + timedelta(days=8)
        self.slotD.save()
        self.assertEqual(self.slotA.sequence, 4)
        self.assertEqual(self.slotB.sequence, 1)
        self.assertEqual(self.slotC.sequence, 2)
        self.assertEqual(self.slotD.sequence, 3)


class TeamParticipantLimitTestCase(BluebottleTestCase):
    def setUp(self):
        self.activity = ScheduleActivityFactory.create(team_activity='teams')
        self.team = TeamFactory.create(activity=self.activity)

    def test_no_limit(self):
        self.assertIsNone(self.team.effective_participant_limit)

    def test_activity_default(self):
        self.activity.team_participant_limit = 10
        self.activity.save()

        self.assertEqual(self.team.effective_participant_limit, 10)

    def test_own_limit_without_activity_default(self):
        self.team.participant_limit = 4

        self.assertEqual(self.team.effective_participant_limit, 4)

    def test_own_limit_replaces_activity_default(self):
        self.activity.team_participant_limit = 10
        self.activity.save()
        self.team.participant_limit = 4

        self.assertEqual(self.team.effective_participant_limit, 4)

    def test_own_limit_of_zero_replaces_activity_default(self):
        self.activity.team_participant_limit = 10
        self.activity.save()
        self.team.participant_limit = 0

        self.assertEqual(self.team.effective_participant_limit, 0)

    def test_changed_activity_default_applies_to_team_without_own_limit(self):
        other_team = TeamFactory.create(activity=self.activity, participant_limit=4)
        self.activity.team_participant_limit = 10
        self.activity.save()

        self.team.refresh_from_db()
        other_team.refresh_from_db()
        self.assertEqual(self.team.effective_participant_limit, 10)
        self.assertEqual(other_team.effective_participant_limit, 4)


class TeamParticipantCountTestCase(BluebottleTestCase):
    def setUp(self):
        self.activity = ScheduleActivityFactory.create(team_activity='teams')
        self.team = TeamFactory.create(activity=self.activity)

    def test_counts_the_captain(self):
        self.assertEqual(self.team.participant_count, 1)

    def test_counts_active_members(self):
        TeamMemberFactory.create_batch(2, team=self.team)

        self.assertEqual(self.team.participant_count, 3)

    def test_ignores_withdrawn_members(self):
        member = TeamMemberFactory.create(team=self.team)
        member.states.withdraw(save=True)

        self.assertEqual(self.team.participant_count, 1)

    def test_ignores_removed_members(self):
        member = TeamMemberFactory.create(team=self.team)
        member.states.remove(save=True)

        self.assertEqual(self.team.participant_count, 1)
