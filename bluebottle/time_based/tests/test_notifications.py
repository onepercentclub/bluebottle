from datetime import date, datetime, timedelta, timezone

from bluebottle.activities.messages.activity_manager import (
    ActivityRejectedNotification, ActivityCancelledNotification,
    ActivitySucceededNotification, ActivityRestoredNotification,
    ActivityExpiredNotification
)
from bluebottle.initiatives.models import InitiativePlatformSettings
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.geo import GeolocationFactory
from bluebottle.test.utils import NotificationTestCase
from bluebottle.time_based.messages import (
    ParticipantRemovedNotification, ParticipantFinishedNotification,
    ParticipantWithdrewNotification, NewParticipantNotification, ManagerParticipantAddedOwnerNotification,
    ParticipantRemovedOwnerNotification, ParticipantJoinedNotification,
    SlotCancelledNotification, ParticipantAddedNotification,
    ParticipantSlotParticipantRegisteredNotification,
    ManagerSlotParticipantRegisteredNotification,
    ManagerSlotParticipantWithdrewNotification,
    SpotOpenedNotification,
    InterestRegisteredNotification,
)
from bluebottle.time_based.messages.messages import (
    TeamAddedNotification, ManagerTeamAddedOwnerNotification,
    ReminderTeamSlotNotification,
)
from bluebottle.time_based.messages.thank_you import TeamThankYouNotification
from bluebottle.time_based.messages.activity_manager import PastActivityRegisteredNotification
from bluebottle.time_based.messages.messages import TeamParticipantRemovedNotification
from bluebottle.time_based.messages.participants import RegisteredActivityParticipantAddedNotification
from bluebottle.time_based.messages.registrations import (
    ManagerRegistrationCreatedNotification,
    ManagerRegistrationCreatedReviewNotification, DateUserJoinedNotification,
    ManagerTeamRegistrationCreatedNotification, ManagerTeamRegistrationCreatedReviewNotification,
    TeamAppliedNotification, TeamJoinedNotification, UserTeamRegistrationAcceptedNotification,
)
from bluebottle.time_based.messages.reviewer import ActivityRegisteredReviewerNotification
from bluebottle.time_based.messages.teams import (
    ManagerTeamRemovedNotification, ManagerTeamWithdrewNotification,
    UserTeamRemovedNotification, UserTeamWithdrewNotification, UserTeamScheduledNotification,
    CaptainTeamMemberJoinedNotification, CaptainTeamMemberRemovedNotification,
    CaptainTeamMemberWithdrewNotification, UserTeamMemberJoinedNotification,
    UserTeamMemberRemovedNotification, UserTeamMemberWithdrewNotification,
    UserTeamMemberScheduledNotification, UserTeamDetailsChangedNotification,
    CaptainTeamDetailsChangedNotification, UserTeamMemberTeamWithdrewNotification,
    UserTeamUnscheduledNotification, CaptainTeamUnscheduledNotification,
    CaptainTeamFullNotification, CaptainTeamReopenedNotification,
)
from bluebottle.time_based.tests.factories import (
    DateActivityFactory, DateParticipantFactory, DateActivitySlotFactory,
    DeadlineActivityFactory, DeadlineRegistrationFactory, DateRegistrationFactory, RegisteredDateActivityFactory,
    RegisteredDateParticipantFactory, InterestFactory, ScheduleActivityFactory,
    TeamScheduleRegistrationFactory, TeamFactory, TeamMemberFactory
)
from django.contrib.gis.geos import Point
from django.template import defaultfilters
from django.utils.timezone import now


class DateActivityNotificationTestCase(NotificationTestCase):

    def setUp(self):
        self.obj = DateActivityFactory.create(
            title="Save the world!"
        )

    def test_activity_rejected_notification(self):
        self.message_class = ActivityRejectedNotification
        self.create()
        self.assertRecipients([self.obj.owner])
        self.assertSubject('Your activity "Save the world!" has been rejected')
        self.assertBodyContains('Unfortunately your activity "Save the world!" has been rejected.')
        self.assertActionLink(self.obj.get_absolute_url())

    def test_activity_cancelled_notification(self):
        self.message_class = ActivityCancelledNotification
        self.create()
        self.assertRecipients([self.obj.owner])
        self.assertSubject('Your activity "Save the world!" has been cancelled')
        self.assertBodyContains('Unfortunately your activity "Save the world!" has been cancelled.')
        self.assertActionLink(self.obj.get_absolute_url())

    def test_activity_restored_notification(self):
        self.message_class = ActivityRestoredNotification
        self.create()
        self.assertRecipients([self.obj.owner])
        self.assertSubject('The activity "Save the world!" has been restored')
        self.assertBodyContains('Your activity "Save the world!" has been restored.')
        self.assertActionLink(self.obj.get_absolute_url())

    def test_activity_expired_notification(self):
        self.message_class = ActivityExpiredNotification
        self.create()
        self.assertRecipients([self.obj.owner])
        self.assertSubject('The registration deadline for your activity "Save the world!" has expired')
        self.assertBodyContains(
            'Unfortunately, no one signed up for your activity '
            '"Save the world!" before the deadline passed. '
            'That’s why we have cancelled the activity.')
        self.assertBodyContains(
            'No worries, you can always reopen the activity by extending the deadline '
            'or start a new activity and try again.')
        self.assertBodyContains(
            'Do you need tips to make your activity stand out? '
            'Get in touch with the platform manager by replying to this email.')
        self.assertActionLink(self.obj.get_absolute_url())

    def test_activity_succeeded_notification(self):
        self.message_class = ActivitySucceededNotification
        self.create()
        self.assertRecipients([self.obj.owner])
        self.assertSubject('Your activity "Save the world!" has succeeded 🎉')
        self.assertBodyContains(
            'You did it! Your activity "Save the world!" has succeeded, '
            'that calls for a celebration!')
        self.assertActionLink(self.obj.get_absolute_url())


class DateParticipantNotificationTestCase(NotificationTestCase):

    def setUp(self):
        self.supporter = BlueBottleUserFactory.create(
            first_name='Frans',
            last_name='Beckenbauer'
        )
        self.owner = BlueBottleUserFactory.create()
        self.activity = DateActivityFactory.create(
            title="Save the world!",
            owner=self.owner,
            slots=[]
        )
        self.registration = DateRegistrationFactory.create(
            answer='Par-bleu yellow'
        )
        self.slots = DateActivitySlotFactory.create_batch(
            3,
            activity=self.activity
        )
        self.obj = DateParticipantFactory.create(
            activity=self.activity,
            registration=self.registration,
            user=self.supporter,
            slot=self.slots[0]
        )

    def test_participant_registered_notification(self):
        self.obj = DateParticipantFactory.create(
            activity=self.activity,
            slot=self.obj.activity.slots.first(),
            user=self.supporter
        )
        self.message_class = ParticipantSlotParticipantRegisteredNotification
        self.create()
        self.assertRecipients([self.supporter])
        self.assertSubject('You\'ve registered for a time slot for the activity "Save the world!"')
        self.assertBodyContains('You are registered for a time slot for the activity')
        self.assertActionLink(self.obj.slot.get_absolute_url())
        self.assertActionTitle('View activity')

    def test_participant_registered_with_hour_registration(self):
        settings = InitiativePlatformSettings.load()
        settings.hour_registration = 'per_activity'
        settings.save()
        self.activity.hour_registration_data = 'https://example.com'
        self.activity.save()
        self.obj = DateParticipantFactory.create(
            activity=self.activity,
            slot=self.obj.activity.slots.first(),
            user=self.supporter
        )
        self.message_class = ParticipantSlotParticipantRegisteredNotification
        self.create()
        self.assertBodyContains('Make sure to register your hours')

    def test_participant_registered_with_review_link(self):
        self.activity.review_link = 'https://example.com'
        self.activity.save()
        participant = DateParticipantFactory.create(
            activity=self.activity,
            slot=self.obj.activity.slots.first(),
            user=self.supporter
        )
        self.obj = participant.registration
        self.message_class = DateUserJoinedNotification
        self.create()
        self.assertBodyContains('https://example.com')
        self.assertBodyContains('Revisit the external link')

    def test_slot_participant_withdrew_notification(self):
        self.obj = DateParticipantFactory.create(
            activity=self.activity,
            slot=self.obj.activity.slots.first(),
            user=self.supporter
        )
        self.message_class = ManagerSlotParticipantWithdrewNotification
        self.create()
        self.assertRecipients([self.owner])
        self.assertSubject('A participant has withdrawn from a time slot for your activity "Save the world!"')
        self.assertBodyContains(f'{self.supporter.full_name} has withdrawn from a time slot for your activity')
        self.assertActionLink(self.obj.slot.get_absolute_url())
        self.assertActionTitle('View this activity')

    def test_participant_registered_manager(self):
        self.activity.review_title = 'What is your favorite color?'
        self.activity.save()
        self.obj = DateParticipantFactory.create(
            activity=self.activity,
            slot=self.obj.activity.slots.first(),
            user=self.supporter,
        )
        self.obj.registration = self.registration
        self.message_class = ManagerSlotParticipantRegisteredNotification
        self.create()
        self.assertRecipients([self.activity.owner])
        self.assertSubject('A participant has registered for a time slot for your activity "Save the world!"')
        self.assertBodyContains('has registered for a time slot for your activity')
        self.assertBodyContains('What is your favorite color?')
        self.assertBodyContains('Par-bleu yellow')

    def test_participant_registered_manager_location_without_timezone(self):
        slot = self.activity.slots.first()
        slot.location = GeolocationFactory.create(position=Point(51.4, 5.4))
        slot.is_online = False
        slot.save()
        self.assertIsNone(slot.location.timezone)

        self.obj = DateParticipantFactory.create(
            activity=self.activity,
            slot=slot,
            user=self.supporter,
        )
        self.message_class = ManagerSlotParticipantRegisteredNotification
        self.create()
        self.assertRecipients([self.activity.owner])
        self.assertBodyContains('has registered for a time slot for your activity')

    def test_new_participant_notification(self):
        self.activity.review_title = 'What is your favorite color?'
        self.activity.save()
        self.obj = DateParticipantFactory.create(
            activity=self.activity,
            slot=self.obj.activity.slots.first(),
            user=self.supporter
        )
        self.obj.registration = self.registration
        self.message_class = NewParticipantNotification
        self.create()
        self.assertRecipients([self.activity.owner])
        self.assertSubject('A new participant has joined your activity "Save the world!" 🎉')
        self.assertBodyContains('Frans Beckenbauer has joined your activity "Save the world!"')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View this activity')
        self.assertBodyContains('What is your favorite color?')
        self.assertBodyContains('Par-bleu yellow')

    def test_participant_removed_notification(self):
        self.message_class = ParticipantRemovedNotification
        self.create()
        self.assertRecipients([self.supporter])
        self.assertSubject('You have been removed as participant for the activity "Save the world!"')
        self.assertBodyContains('You have been removed as participant for the activity "Save the world!"')
        self.assertActionLink('http://test.localhost:3000/initiatives/activities/list')
        self.assertActionTitle('View all activities')

    def test_participant_finished_notification(self):
        self.message_class = ParticipantFinishedNotification
        self.create()
        self.assertRecipients([self.supporter])
        self.assertSubject('Your contribution to the activity "Save the world!" is successful 🎉')
        self.assertBodyContains('Congratulations! Your contribution to the activity "Save the world!" is finished.')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View activity')

    def test_participant_withdrew_notification(self):
        self.message_class = ParticipantWithdrewNotification
        self.create()
        self.assertRecipients([self.owner])
        self.assertSubject('A participant has withdrawn from your activity "Save the world!"')
        self.assertBodyContains('Frans Beckenbauer has withdrawn from your activity "Save the world!"')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View this activity')

    def test_participant_added_owner_notification(self):
        self.message_class = ManagerParticipantAddedOwnerNotification
        self.create()
        self.assertRecipients([self.owner])
        self.assertSubject('A participant has been added to your activity "Save the world!" 🎉')
        self.assertBodyContains('Frans Beckenbauer has been added to your activity "Save the world!"')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View this activity')

    def test_participant_added_notification(self):
        self.message_class = ParticipantAddedNotification
        self.create()
        self.assertRecipients([self.supporter])
        self.assertSubject('You have been added to the activity "Save the world!" 🎉')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View activity')

    def test_participant_removed_owner_notification(self):
        self.message_class = ParticipantRemovedOwnerNotification
        self.create()
        self.assertRecipients([self.owner])
        self.assertSubject('A participant has been removed from your activity "Save the world!"')
        self.assertBodyContains('Frans Beckenbauer has been removed from your activity "Save the world!"')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View this activity')

    def test_participant_joined_notification(self):
        DateParticipantFactory.create(
            activity=self.activity,
            slot=self.obj.activity.slots.first(),
            user=self.supporter
        )

        self.message_class = ParticipantJoinedNotification
        self.create()
        self.assertRecipients([self.supporter])
        self.assertSubject('You have joined the activity "Save the world!"')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View activity')
        self.assertBodyContains(
            'Go to the activity page to see the times in your own timezone and add them to your calendar.'
        )


class DateSlotNotificationTestCase(NotificationTestCase):
    def setUp(self):
        self.activity = DateActivityFactory.create(
            title="Save the world!"
        )

        self.obj = DateActivitySlotFactory.create(
            activity=self.activity
        )

    def test_slot_cancelled(self):
        self.message_class = SlotCancelledNotification
        self.create()
        self.assertRecipients([self.activity.owner])
        self.assertSubject('A slot for your activity "Save the world!" has been cancelled')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View this activity')

    def test_slot_cancelled_with_participant(self):
        participant = DateParticipantFactory.create(
            status='accepted',
            slot=self.obj,
            activity=self.activity
        )

        self.message_class = SlotCancelledNotification
        self.create()
        self.assertRecipients([self.activity.owner, participant.user])
        self.assertSubject('A slot for your activity "Save the world!" has been cancelled')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View this activity')


class DeadlineRegistrationNotificationTestCase(NotificationTestCase):

    def setUp(self):
        self.supporter = BlueBottleUserFactory.create(
            first_name='Frans',
            last_name='Beckenbauer'
        )

        self.activity = DeadlineActivityFactory.create(
            title="Save the world!",
            review=False
        )

        self.obj = DeadlineRegistrationFactory.create(
            activity=self.activity,
            user=self.supporter
        )

    def test_manager_registration_created(self):
        self.message_class = ManagerRegistrationCreatedNotification
        self.create()
        self.assertRecipients([self.activity.owner])
        self.assertSubject('You have a new participant for your activity "Save the world!" 🎉')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View this activity')

    def test_manager_registration_created_review(self):
        self.activity.review = True
        self.activity.save()
        self.message_class = ManagerRegistrationCreatedReviewNotification
        self.create()
        self.assertRecipients([self.activity.owner])
        self.assertSubject('You have a new application for your activity "Save the world!" 🎉')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View this activity')


class RegisteredDateActivityNotificationTestCase(NotificationTestCase):

    def setUp(self):
        self.owner = BlueBottleUserFactory.create(
            first_name='Frans',
            last_name='Beckenbauer'
        )

        self.reviewer = BlueBottleUserFactory.create(
            first_name='Oliver',
            last_name='Kahn',
            is_staff=True,
            submitted_initiative_notifications=True
        )

        self.obj = RegisteredDateActivityFactory.create(
            title="Save the world!",
            owner=self.owner
        )

    def test_activity_registered_reviewer(self):
        self.message_class = ActivityRegisteredReviewerNotification
        self.create()
        self.assertRecipients([self.reviewer])
        self.assertSubject('A new activity has been registered on Test')
        self.assertActionLink(self.obj.get_absolute_url())
        self.assertActionTitle('View this activity')

    def test_activity_registered(self):
        self.message_class = PastActivityRegisteredNotification
        self.create()
        self.assertRecipients([self.owner])
        self.assertSubject('Your activity on Test has been registered!')
        self.assertActionLink(self.obj.get_absolute_url())
        self.assertActionTitle('View activity')


class RegisteredDateParticipantNotificationTestCase(NotificationTestCase):

    def setUp(self):
        self.supporter = BlueBottleUserFactory.create(
            first_name='Frans',
            last_name='Beckenbauer'
        )

        self.activity = RegisteredDateActivityFactory.create(
            title="Save the world!",
        )

        self.obj = RegisteredDateParticipantFactory.create(
            activity=self.activity,
            user=self.supporter
        )

    def test_participant_added(self):
        self.message_class = RegisteredActivityParticipantAddedNotification
        self.create()
        self.assertRecipients([self.obj.user])
        self.assertSubject('You have been added to the activity "Save the world!"')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View activity')


class SpotOpenedNotificationTestCase(NotificationTestCase):

    def test_deadline_activity(self):
        interested = BlueBottleUserFactory.create(first_name='Ada')
        other = BlueBottleUserFactory.create(first_name='Grace')
        self.obj = DeadlineActivityFactory.create(
            title="Save the world!",
            status='full',
            capacity=1,
            is_online=True,
            location=None,
        )
        InterestFactory.create(activity=self.obj, user=interested)
        InterestFactory.create(activity=self.obj, user=other)

        self.message_class = SpotOpenedNotification
        self.create()
        self.assertRecipients([interested, other])
        self.assertSubject('A spot has opened up for an activity on Test.')
        self.assertBodyContains('Good news, a spot has opened up for the activity:')
        self.assertBodyContains('Save the world!')
        self.assertBodyContains('first-come, first-served')
        self.assertBodyContains(
            'Changed your mind? You can withdraw your interest at any time on the activity page.'
        )
        self.assertActionLink(self.obj.get_absolute_url() + '?spotOpened=true')
        self.assertActionTitle('View activity')

    def test_date_slot(self):
        interested = BlueBottleUserFactory.create(first_name='Ada')
        activity = DateActivityFactory.create(
            title="Save the world!",
            slots=[],
        )
        self.obj = DateActivitySlotFactory.create(
            activity=activity,
            status='full',
            capacity=1,
            is_online=True,
            location=None,
        )
        InterestFactory.create(activity=activity, slot=self.obj, user=interested)

        self.message_class = SpotOpenedNotification
        self.create()
        self.assertRecipients([interested])
        self.assertSubject('A spot has opened up for an activity on Test.')
        self.assertBodyContains('Save the world!')
        self.assertBodyContains(self.obj.title)
        self.assertActionLink(self.obj.get_absolute_url() + '&spotOpened=true')
        self.assertActionTitle('View activity')

    def test_date_slot_only_notifies_interested_users_for_that_slot(self):
        interested = BlueBottleUserFactory.create(first_name='Ada')
        other = BlueBottleUserFactory.create(first_name='Grace')
        activity = DateActivityFactory.create(
            title="Save the world!",
            slots=[],
        )
        self.obj = DateActivitySlotFactory.create(
            activity=activity,
            status='full',
            capacity=1,
        )
        other_slot = DateActivitySlotFactory.create(
            activity=activity,
            status='full',
            capacity=1,
        )
        InterestFactory.create(activity=activity, slot=self.obj, user=interested)
        InterestFactory.create(activity=activity, slot=other_slot, user=other)

        self.message_class = SpotOpenedNotification
        self.create()
        self.assertRecipients([interested])

    def test_date_slot_does_not_leak_online_meeting_url(self):
        interested = BlueBottleUserFactory.create(first_name='Ada')
        slot_location = GeolocationFactory.create()
        activity = DateActivityFactory.create(
            title="Save the world!",
            slots=[],
        )
        self.obj = DateActivitySlotFactory.create(
            activity=activity,
            status='full',
            capacity=1,
            is_online=True,
            location=slot_location,
            online_meeting_url='https://example.com/secret-meeting',
        )
        InterestFactory.create(activity=activity, slot=self.obj, user=interested)

        self.message_class = SpotOpenedNotification
        self.create()
        self.assertRecipients([interested])
        context = self.message.get_context(interested)
        self.assertEqual(len(context['slots']), 1)
        self.assertFalse(context['slots'][0].get('online_meeting_url'))
        self.assertNotIn('online_meeting_url', context)
        self.assertBodyNotContains('https://example.com/secret-meeting')
        self.assertBodyNotContains(slot_location.formatted_address)

    def test_deadline_activity_includes_location(self):
        interested = BlueBottleUserFactory.create(first_name='Ada')
        location = GeolocationFactory.create()
        start = date.today() + timedelta(days=7)
        deadline = date.today() + timedelta(days=14)
        self.obj = DeadlineActivityFactory.create(
            title="Save the world!",
            status='full',
            capacity=1,
            is_online=False,
            location=location,
            start=start,
            deadline=deadline,
            registration_deadline=None,
        )
        InterestFactory.create(activity=self.obj, user=interested)

        self.message_class = SpotOpenedNotification
        self.create()
        self.assertRecipients([interested])
        self.assertBodyContains(location.formatted_address)
        self.assertBodyNotContains(defaultfilters.date(start))
        self.assertBodyNotContains(defaultfilters.date(deadline))

    def test_deadline_activity_with_review(self):
        interested = BlueBottleUserFactory.create(first_name='Ada')
        self.obj = DeadlineActivityFactory.create(
            title="Save the world!",
            status='full',
            capacity=1,
            review=True,
        )
        InterestFactory.create(activity=self.obj, user=interested)

        self.message_class = SpotOpenedNotification
        self.create()
        self.assertBodyContains(
            "Head to the activity page to apply. You'll need to wait to be approved before you can participate."
        )
        self.assertBodyNotContains('first-come, first-served')

    def test_date_slot_with_review(self):
        interested = BlueBottleUserFactory.create(first_name='Ada')
        activity = DateActivityFactory.create(
            title="Save the world!",
            slots=[],
            review=True,
        )
        self.obj = DateActivitySlotFactory.create(
            activity=activity,
            status='full',
            capacity=1,
        )
        InterestFactory.create(activity=activity, slot=self.obj, user=interested)

        self.message_class = SpotOpenedNotification
        self.create()
        self.assertBodyContains(
            "Head to the activity page to apply. You'll need to wait to be approved before you can participate."
        )
        self.assertBodyNotContains('first-come, first-served')

    def test_no_recipients_without_interest(self):
        self.obj = DeadlineActivityFactory.create(
            title="Save the world!",
            status='full',
            capacity=1,
            registration_deadline=None,
        )
        self.message_class = SpotOpenedNotification
        self.create()
        self.assertRecipients([])


class InterestRegisteredNotificationTestCase(NotificationTestCase):

    def test_deadline_activity(self):
        user = BlueBottleUserFactory.create(first_name='Ada')
        activity = DeadlineActivityFactory.create(
            title="Save the world!",
            status='full',
            capacity=1,
        )
        self.obj = InterestFactory.create(activity=activity, user=user)

        self.message_class = InterestRegisteredNotification
        self.create()
        self.assertRecipients([user])
        self.assertSubject("You'll be notified if a spot opens up for Save the world!")
        self.assertBodyContains("You've asked to be notified if a spot opens up for:")
        self.assertBodyContains('Save the world!')
        self.assertBodyContains('first-come, first-served')
        self.assertBodyContains(
            'Changed your mind? You can withdraw your interest at any time on the activity page.'
        )
        self.assertActionLink(activity.get_absolute_url())
        self.assertActionTitle('View activity')

    def test_date_slot(self):
        user = BlueBottleUserFactory.create(first_name='Ada')
        activity = DateActivityFactory.create(
            title="Save the world!",
            slots=[],
        )
        slot = DateActivitySlotFactory.create(
            activity=activity,
            status='full',
            capacity=1,
        )
        self.obj = InterestFactory.create(activity=activity, slot=slot, user=user)

        self.message_class = InterestRegisteredNotification
        self.create()
        self.assertRecipients([user])
        self.assertSubject("You'll be notified if a spot opens up for Save the world!")
        self.assertBodyContains("You've asked to be notified if a spot opens up for:")
        self.assertBodyContains('Save the world!')
        self.assertBodyContains('first-come, first-served')
        self.assertBodyContains(
            'Changed your mind? You can withdraw your interest at any time on the activity page.'
        )
        self.assertActionLink(activity.get_absolute_url())
        self.assertActionTitle('View activity')

    def test_deadline_activity_with_review(self):
        user = BlueBottleUserFactory.create(first_name='Ada')
        activity = DeadlineActivityFactory.create(
            title="Save the world!",
            status='full',
            capacity=1,
            review=True,
        )
        self.obj = InterestFactory.create(activity=activity, user=user)

        self.message_class = InterestRegisteredNotification
        self.create()
        self.assertBodyContains(
            "You'll need to apply and wait to be approved before you can participate."
        )
        self.assertBodyNotContains('first-come, first-served')


class TeamScheduleRegistrationNotificationTestCase(NotificationTestCase):

    def setUp(self):
        self.captain = BlueBottleUserFactory.create(
            first_name='Frans',
            last_name='Beckenbauer',
            email='frans@example.com',
        )

        self.activity = ScheduleActivityFactory.create(
            title="Save the world!",
            team_activity=True,
            review=False,
        )

        self.obj = TeamScheduleRegistrationFactory.create(
            activity=self.activity,
            user=self.captain,
        )
        self.team = TeamFactory.create(
            registration=self.obj,
            activity=self.activity,
            user=self.captain,
        )

    def test_manager_team_registration_created(self):
        self.message_class = ManagerTeamRegistrationCreatedNotification
        self.create()
        self.assertRecipients([self.activity.owner])
        self.assertSubject('You have a new team for your activity "Save the world!" 🎉')
        self.assertBodyContains('Frans Beckenbauer has registered their team for your activity "Save the world!"!')
        self.assertBodyContains(
            'Contact the team captain Frans Beckenbauer to discuss a specific date, time and location'
        )
        self.assertBodyNotContains('review the application')
        self.assertBodyContains('Team captain contact details:')
        self.assertActionLink(
            self.activity.get_absolute_url() + '?teamId={}'.format(self.team.pk)
        )
        self.assertActionTitle('View team')

    def test_manager_team_registration_created_review(self):
        self.activity.review = True
        self.activity.save()

        self.message_class = ManagerTeamRegistrationCreatedReviewNotification
        self.create()
        self.assertRecipients([self.activity.owner])
        self.assertSubject('A new team has applied to your activity "Save the world!" 🎉')
        self.assertBodyContains('Frans Beckenbauer has registered their team for your activity "Save the world!"!')
        self.assertBodyContains(
            'Go to your activity to review the application and accept or reject them.'
        )
        self.assertBodyContains(
            'If accepted then contact the team captain Frans Beckenbauer to discuss a specific date'
        )
        self.assertBodyContains('Team captain contact details:')
        self.assertActionLink(
            self.activity.get_absolute_url() + '?teamId={}'.format(self.team.pk)
        )
        self.assertActionTitle('View team')

    def test_team_applied(self):
        self.message_class = TeamAppliedNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject(f'Your team\'s application for "{self.activity.title}" is being reviewed')
        self.assertActionLink(
            self.activity.get_absolute_url() + '?teamId={}'.format(self.team.pk)
        )
        self.assertActionTitle('View team')
        self.assertBodyContains('You have registered your team for')
        self.assertBodyContains('The activity manager will review your application.')

    def test_team_joined(self):
        self.message_class = TeamJoinedNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject(f'Your team has joined "{self.activity.title}"')
        self.assertBodyContains('You registered your team to an activity on')
        self.assertBodyNotContains('The activity manager will review your application.')
        self.assertActionLink(
            self.activity.get_absolute_url() + '?teamId={}'.format(self.team.pk)
        )
        self.assertActionTitle('View team')

    def test_user_team_registration_accepted(self):
        self.message_class = UserTeamRegistrationAcceptedNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject('Your team has been accepted to the activity "Save the world!"')
        self.assertActionLink(
            self.activity.get_absolute_url() + '?teamId={}'.format(self.team.pk)
        )
        self.assertActionTitle('View team')

    def test_team_added(self):
        self.message_class = TeamAddedNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertActionLink(
            self.activity.get_absolute_url() + '?teamId={}'.format(self.team.pk)
        )
        self.assertActionTitle('View team')

    def test_manager_team_added(self):
        self.message_class = ManagerTeamAddedOwnerNotification
        self.create()
        self.assertRecipients([self.activity.owner])
        self.assertActionLink(
            self.activity.get_absolute_url() + '?teamId={}'.format(self.team.pk)
        )
        self.assertActionTitle('View team')


class TeamNotificationTestCase(NotificationTestCase):

    def setUp(self):
        self.captain = BlueBottleUserFactory.create(
            first_name='Frans',
            last_name='Beckenbauer',
        )
        self.member = BlueBottleUserFactory.create(
            first_name='Gerd',
            last_name='Muller',
        )

        self.activity = ScheduleActivityFactory.create(
            title="Save the world!",
            team_activity=True,
            review=False,
        )

        self.registration = TeamScheduleRegistrationFactory.create(
            activity=self.activity,
            user=self.captain,
        )
        self.team = TeamFactory.create(
            registration=self.registration,
            activity=self.activity,
            user=self.captain,
        )
        self.team_member = TeamMemberFactory.create(
            team=self.team,
            user=self.member,
        )
        self.team.slots.update(
            start=now() + timedelta(days=7),
            duration=timedelta(hours=2),
        )
        self.slot = self.team.slots.first()
        self.team_link = self.activity.get_absolute_url() + '?teamId={}'.format(self.team.pk)


class TeamMessagesNotificationTestCase(TeamNotificationTestCase):

    def setUp(self):
        super().setUp()
        self.obj = self.team

    def assertTeamDetails(self, lines):
        paragraphs = [
            list(paragraph.stripped_strings) for paragraph in self._html.find_all('p')
        ]
        self.assertIn(lines, paragraphs)

    def test_manager_team_removed(self):
        self.message_class = ManagerTeamRemovedNotification
        self.create()
        self.assertRecipients([self.activity.owner])
        self.assertSubject('A team has been removed from your activity "Save the world!"')
        self.assertActionLink(self.team_link)
        self.assertActionTitle('Open your team')

    def test_manager_team_withdrew(self):
        self.message_class = ManagerTeamWithdrewNotification
        self.create()
        self.assertRecipients([self.activity.owner])
        self.assertSubject('A team has withdrawn from your activity "Save the world!"')
        self.assertActionLink(self.team_link)
        self.assertActionTitle('Open your team')

    def test_user_team_removed(self):
        self.message_class = UserTeamRemovedNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject('Your team was removed from the activity "Save the world!"')
        self.assertActionLink('http://test.localhost/en/activities/list')
        self.assertActionTitle('View all activities')

    def test_user_team_withdrew(self):
        self.message_class = UserTeamWithdrewNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject('You withdrew your team from the activity "Save the world!"')
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View activity')

    def test_user_team_scheduled(self):
        self.message_class = UserTeamScheduledNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject('Your team has been scheduled for the activity "Save the world!"')
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')

    def schedule_slot(self):
        self.slot.start = datetime(2050, 5, 2, 8, 0, tzinfo=timezone.utc)
        self.slot.duration = timedelta(hours=2)
        self.slot.is_online = True
        self.slot.save()

    def test_captain_team_full(self):
        self.message_class = CaptainTeamFullNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject('Your team for the activity "Save the world!" is full')
        self.assertHtmlBodyContains(
            'Your team for the activity "Save the world!" is full. '
            'New people can no longer join your team. '
            'If a place opens up, we\'ll let you know.'
        )
        self.assertBodyNotContains('participant limit')
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')

    def test_captain_team_full_scheduled(self):
        self.schedule_slot()
        self.message_class = CaptainTeamFullNotification
        self.create()
        self.assertTeamDetails(
            ['Team Frans Beckenbauer', 'May 2, 2050, 10 a.m. - noon (CEST)']
        )

    def test_captain_team_full_not_scheduled(self):
        self.team.slots.update(start=None, duration=None)
        self.message_class = CaptainTeamFullNotification
        self.create()
        self.assertTeamDetails(['Team Frans Beckenbauer'])

    def test_captain_team_full_incomplete_slot(self):
        self.assertEqual(self.slot.status, 'new')
        self.message_class = CaptainTeamFullNotification
        self.create()
        self.assertTeamDetails(['Team Frans Beckenbauer'])

    def test_captain_team_full_running(self):
        self.schedule_slot()
        self.slot.states.start(save=True)
        self.message_class = CaptainTeamFullNotification
        self.create()
        self.assertTeamDetails(
            ['Team Frans Beckenbauer', 'May 2, 2050, 10 a.m. - noon (CEST)']
        )

    def test_captain_team_full_without_slot(self):
        self.team.slots.all().delete()
        self.message_class = CaptainTeamFullNotification
        self.create()
        self.assertTeamDetails(['Team Frans Beckenbauer'])

    def test_captain_team_reopened(self):
        self.message_class = CaptainTeamReopenedNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject('Your team for the activity "Save the world!" has re-opened')
        self.assertHtmlBodyContains(
            'Your team for the activity "Save the world!" has re-opened. '
            'New people can join your team, and you can invite or add more people.'
        )
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')

    def test_captain_team_reopened_scheduled(self):
        self.team.slots.update(
            start=datetime(2050, 5, 2, 8, 0, tzinfo=timezone.utc),
            duration=timedelta(hours=2),
            is_online=True,
            status='scheduled',
        )
        self.message_class = CaptainTeamReopenedNotification
        self.create()
        self.assertTeamDetails(
            ['Team Frans Beckenbauer', 'May 2, 2050, 10 a.m. - noon (CEST)']
        )

    def test_captain_team_reopened_running(self):
        self.team.slots.update(
            start=datetime(2050, 5, 2, 8, 0, tzinfo=timezone.utc),
            duration=timedelta(hours=2),
            is_online=True,
            status='running',
        )
        self.message_class = CaptainTeamReopenedNotification
        self.create()
        self.assertTeamDetails(
            ['Team Frans Beckenbauer', 'May 2, 2050, 10 a.m. - noon (CEST)']
        )

    def test_captain_team_reopened_not_scheduled(self):
        self.team.slots.update(start=None, duration=None)
        self.message_class = CaptainTeamReopenedNotification
        self.create()
        self.assertTeamDetails(['Team Frans Beckenbauer'])

    def test_captain_team_reopened_cancelled_slot(self):
        self.team.slots.update(status='cancelled')
        self.message_class = CaptainTeamReopenedNotification
        self.create()
        self.assertTeamDetails(['Team Frans Beckenbauer'])

    def test_captain_team_reopened_without_slot(self):
        self.team.slots.all().delete()
        self.message_class = CaptainTeamReopenedNotification
        self.create()
        self.assertTeamDetails(['Team Frans Beckenbauer'])

    def test_team_thank_you(self):
        self.message_class = TeamThankYouNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')


class TeamMemberMessagesNotificationTestCase(TeamNotificationTestCase):

    def setUp(self):
        super().setUp()
        self.obj = self.team_member

    def test_captain_team_member_joined(self):
        self.message_class = CaptainTeamMemberJoinedNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject('Someone has joined your team on Test')
        self.assertActionLink(self.team_link)
        self.assertActionTitle('Open your team')

    def test_captain_team_member_removed(self):
        self.message_class = CaptainTeamMemberRemovedNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject(
            'A participant has been removed from your team for the activity "Save the world!"'
        )
        self.assertActionLink(self.team_link)
        self.assertActionTitle('Open your team')

    def test_captain_team_member_withdrew(self):
        self.message_class = CaptainTeamMemberWithdrewNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject(
            'A participant has withdrawn from your team for the activity "Save the world!"'
        )
        self.assertActionLink(self.team_link)
        self.assertActionTitle('Open your team')

    def test_user_team_member_joined(self):
        self.message_class = UserTeamMemberJoinedNotification
        self.create()
        self.assertRecipients([self.member])
        self.assertSubject("You are now part of Frans Beckenbauer's team on Test")
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')

    def test_user_team_member_removed(self):
        self.message_class = UserTeamMemberRemovedNotification
        self.create()
        self.assertRecipients([self.member])
        self.assertSubject(
            'You have been removed from Frans Beckenbauer\'s team for the activity "Save the world!"'
        )
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')

    def test_user_team_member_withdrew(self):
        self.message_class = UserTeamMemberWithdrewNotification
        self.create()
        self.assertRecipients([self.member])
        self.assertSubject(
            'You have withdrawn from Frans Beckenbauer\'s team for the activity "Save the world!"'
        )
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')

    def test_user_team_member_scheduled(self):
        self.obj = self.team
        self.message_class = UserTeamMemberScheduledNotification
        self.create()
        self.assertRecipients([self.member])
        self.assertSubject('Your team has been scheduled for the activity "Save the world!"')
        self.assertBodyContains('Your team has been scheduled for the activity "Save the world!".')
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')


class TeamSlotMessagesNotificationTestCase(TeamNotificationTestCase):

    def setUp(self):
        super().setUp()
        self.slot.participants.update(status='accepted')
        self.obj = self.slot

    def test_user_team_details_changed(self):
        self.message_class = UserTeamDetailsChangedNotification
        self.create()
        self.assertRecipients([self.member])
        self.assertSubject(
            'The date or location for your team has been changed for the activity "Save the world!"'
        )
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')

    def test_captain_team_details_changed(self):
        self.message_class = CaptainTeamDetailsChangedNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject(
            'The date or location for your team has been changed for the activity "Save the world!"'
        )
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')

    def test_captain_team_details_changed_without_start_has_no_attachment(self):
        self.slot.start = None
        self.message_class = CaptainTeamDetailsChangedNotification
        self.create()
        self.assertNotIn('attachments', self.message.get_context(self.captain))

    def test_user_team_details_changed_without_start_has_no_attachment(self):
        self.slot.start = None
        self.message_class = UserTeamDetailsChangedNotification
        self.create()
        self.assertNotIn('attachments', self.message.get_context(self.member))

    def test_user_team_unscheduled(self):
        self.slot.start = None
        self.message_class = UserTeamUnscheduledNotification
        self.create()
        self.assertRecipients([self.member])
        self.assertSubject('Your team has been unscheduled for the activity "Save the world!"')
        self.assertBodyContains('Your team has been unscheduled for the activity "Save the world!".')
        self.assertBodyContains(
            "The planned date, time or location has been removed, so you don't need to show up as planned."
        )
        self.assertBodyContains("We'll let you know when your team is scheduled again.")
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')
        self.assertNotIn('attachments', self.message.get_context(self.member))

    def test_user_team_unscheduled_skips_inactive_members(self):
        TeamMemberFactory.create(team=self.team, status='withdrawn')
        self.slot.start = None
        self.message_class = UserTeamUnscheduledNotification
        self.create()
        self.assertRecipients([self.member])

    def test_captain_team_unscheduled(self):
        self.slot.start = None
        self.message_class = CaptainTeamUnscheduledNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject('Your team has been unscheduled for the activity "Save the world!"')
        self.assertBodyContains('Your team has been unscheduled for the activity "Save the world!".')
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')
        self.assertNotIn('attachments', self.message.get_context(self.captain))

    def test_reminder_team_slot(self):
        self.message_class = ReminderTeamSlotNotification
        self.create()
        self.assertActionLink(self.team_link)
        self.assertActionTitle('View team')


class TeamParticipantRemovedNotificationTestCase(NotificationTestCase):
    def setUp(self):
        self.activity = ScheduleActivityFactory.create(
            title="Save the world!",
            team_activity='teams',
        )
        self.team = TeamFactory.create(activity=self.activity, name="The A-Team")
        self.obj = TeamMemberFactory.create(team=self.team)
        self.message_class = TeamParticipantRemovedNotification
        self.create()

    def test_recipients(self):
        self.assertRecipients([self.obj.user])

    def test_subject(self):
        self.assertSubject('Your team participation in ‘Save the world!’ has been cancelled')

    def test_body(self):
        self.assertBodyContains(f'Hi {self.obj.user.first_name},')
        self.assertBodyContains(
            "Your participation has been cancelled for The A-Team in the activity 'Save the world!'."
        )

    def test_action(self):
        self.assertActionLink(self.activity.get_absolute_url())
        self.assertActionTitle('View activity')


class UserTeamMemberScheduledNotificationTestCase(NotificationTestCase):
    def setUp(self):
        self.activity = ScheduleActivityFactory.create(
            title="Save the world!",
            team_activity='teams',
            is_online=True,
            online_meeting_url='https://example.com/meeting',
        )
        self.obj = TeamFactory.create(activity=self.activity, name="The A-Team")
        self.team_members = TeamMemberFactory.create_batch(2, team=self.obj)
        self.slot = self.obj.slots.get()
        self.slot.start = now() + timedelta(days=2)
        self.slot.save()
        self.obj.refresh_from_db()

        self.message_class = UserTeamMemberScheduledNotification
        self.create()

    def test_recipients(self):
        self.assertRecipients([member.user for member in self.team_members])

    def test_recipients_exclude_inactive_members(self):
        self.team_members[0].states.withdraw(save=True)
        self.assertRecipients([self.team_members[1].user])

    def test_subject(self):
        self.assertSubject('Your team has been scheduled for the activity "Save the world!"')

    def test_body(self):
        recipient = self.message.get_recipients()[0]
        self.assertBodyContains(f'Hi {recipient.first_name},')
        self.assertBodyContains('Your team has been scheduled for the activity "Save the world!".')
        self.assertBodyContains('Scheduled details:')
        self.assertBodyNotContains('Invite your team members')

    def test_action(self):
        self.assertActionLink(
            self.activity.get_absolute_url() + '?teamId={}'.format(self.obj.pk)
        )
        self.assertActionTitle('View team')

    def test_attachment(self):
        attachments = self.message.attachments()
        self.assertEqual(len(attachments), 1)


class TeamMemberNotificationTestCase(NotificationTestCase):

    def setUp(self):
        self.captain = BlueBottleUserFactory.create(
            first_name='Frans',
            last_name='Beckenbauer'
        )
        self.member = BlueBottleUserFactory.create()
        self.activity = ScheduleActivityFactory.create(
            title="Save the world!",
            team_activity='teams',
        )
        self.team = TeamFactory.create(activity=self.activity, user=self.captain)
        self.obj = TeamMemberFactory.create(team=self.team, user=self.member)

    def test_team_withdrew_notification(self):
        self.message_class = UserTeamMemberTeamWithdrewNotification
        self.create()
        self.assertRecipients([self.member])
        self.assertSubject('Your team has withdrawn from the activity "Save the world!"')
        self.assertBodyContains(
            'Frans Beckenbauer has withdrawn your team from the activity "Save the world!".'
        )
        self.assertBodyContains('there are more activities out there that need your help')
        self.assertActionLink(
            self.activity.get_absolute_url() + f'?teamId={self.team.pk}'
        )
        self.assertActionTitle('View team')


class TeamInviteNotificationTestCase(NotificationTestCase):
    invite_text = (
        "You can invite people to your team while you wait to be scheduled "
        "or do it when the date, time and location is confirmed."
    )

    def setUp(self):
        self.captain = BlueBottleUserFactory.create(first_name='Frans')
        self.activity = ScheduleActivityFactory.create(
            title="Save the world!",
            team_activity="teams",
            review=False,
        )
        self.registration = TeamScheduleRegistrationFactory.create(
            activity=self.activity,
            user=self.captain,
        )
        self.team = TeamFactory.create(
            registration=self.registration,
            activity=self.activity,
            user=self.captain,
        )

    def test_team_applied(self):
        self.obj = self.registration
        self.message_class = TeamAppliedNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertBodyContains(self.invite_text)

    def test_team_registration_accepted(self):
        self.obj = self.registration
        self.message_class = UserTeamRegistrationAcceptedNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject('Your team has been accepted to the activity "Save the world!"')
        self.assertBodyContains(self.invite_text)

    def test_team_scheduled(self):
        slot = self.team.slots.first()
        slot.start = now() + timedelta(days=2)
        slot.duration = timedelta(hours=2)
        slot.location = GeolocationFactory.create()
        slot.save()

        self.obj = self.team
        self.message_class = UserTeamScheduledNotification
        self.create()
        self.assertRecipients([self.captain])
        self.assertSubject('Your team has been scheduled for the activity "Save the world!"')
        self.assertBodyContains(
            "You can invite people to your team and let them join your team."
        )
