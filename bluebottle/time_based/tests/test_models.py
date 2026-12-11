from datetime import timedelta

from django.utils.timezone import now

from bluebottle.initiatives.tests.factories import InitiativeFactory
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


class TeamIsFullTestCase(BluebottleTestCase):
    def setUp(self):
        self.activity = ScheduleActivityFactory.create(team_activity='teams')
        self.team = TeamFactory.create(activity=self.activity)

    def test_without_limit(self):
        TeamMemberFactory.create_batch(5, team=self.team)

        self.assertFalse(self.team.is_full)

    def test_below_limit(self):
        self.team.participant_limit = 3
        self.team.save()
        TeamMemberFactory.create(team=self.team)

        self.assertFalse(self.team.is_full)

    def test_limit_reached(self):
        self.team.participant_limit = 3
        self.team.save()
        TeamMemberFactory.create_batch(2, team=self.team)

        self.assertTrue(self.team.is_full)

    def test_limit_reached_with_activity_default(self):
        self.activity.team_participant_limit = 2
        self.activity.save()
        TeamMemberFactory.create(team=self.team)

        self.assertTrue(self.team.is_full)

    def test_limit_of_zero(self):
        self.team.participant_limit = 0
        self.team.save()

        self.assertTrue(self.team.is_full)

    def test_reopens_after_withdrawal(self):
        self.team.participant_limit = 2
        self.team.save()
        member = TeamMemberFactory.create(team=self.team)
        self.assertTrue(self.team.is_full)

        member.states.withdraw(save=True)

        self.assertFalse(self.team.is_full)

    def test_reopens_after_removal(self):
        self.team.participant_limit = 2
        self.team.save()
        member = TeamMemberFactory.create(team=self.team)
        self.assertTrue(self.team.is_full)

        member.states.remove(save=True)

        self.assertFalse(self.team.is_full)

    def test_reopens_after_higher_limit(self):
        self.team.participant_limit = 2
        self.team.save()
        TeamMemberFactory.create(team=self.team)
        self.assertTrue(self.team.is_full)

        self.team.participant_limit = 3
        self.team.save()

        self.assertFalse(self.team.is_full)

    def test_lower_limit_keeps_participants(self):
        TeamMemberFactory.create_batch(3, team=self.team)

        self.team.participant_limit = 2
        self.team.save()

        self.assertTrue(self.team.is_full)
        self.assertEqual(self.team.team_members.filter(status='active').count(), 4)

    def test_does_not_make_activity_full(self):
        activity = ScheduleActivityFactory.create(
            team_activity='teams',
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            capacity=2,
            review=False,
        )
        team = TeamFactory.create(activity=activity, participant_limit=2)
        TeamMemberFactory.create(team=team)

        activity.refresh_from_db()
        self.assertTrue(team.is_full)
        self.assertEqual(activity.status, 'open')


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
