from datetime import date, timedelta
from io import BytesIO

import icalendar
from django.urls import reverse
from django.utils.timezone import now
from openpyxl import load_workbook
from rest_framework import status

from bluebottle.initiatives.tests.factories import InitiativeFactory
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.projects import ThemeFactory
from bluebottle.test.utils import APITestCase
from bluebottle.time_based.models import ScheduleActivity
from bluebottle.time_based.serializers import (
    ScheduleActivitySerializer,
    ScheduleParticipantSerializer,
    ScheduleParticipantTransitionSerializer,
    ScheduleRegistrationSerializer,
    ScheduleRegistrationTransitionSerializer,
    ScheduleTransitionSerializer, ScheduleSlotSerializer,
)
from bluebottle.time_based.tests.base import (
    TimeBasedActivityAPIExportTestCase,
    TimeBasedActivityDetailAPITestCase,
    TimeBasedActivityListAPITestCase,
    TimeBasedActivityTransitionListAPITestCase,
    TimeBasedParticipantDetailAPITestCase,
    TimeBasedParticipantRelatedListAPITestCase,
    TimeBasedParticipantTransitionListAPITestCase,
    TimeBasedRegistrationDetailAPITestCase,
    TimeBasedRegistrationListAPITestCase,
    TimeBasedRegistrationRelatedAPIListTestCase,
    TimeBasedRegistrationTransitionListAPITestCase,
)
from bluebottle.time_based.tests.factories import (
    ScheduleActivityFactory,
    ScheduleParticipantFactory,
    ScheduleRegistrationFactory,
    TeamFactory,
    TeamMemberFactory,
    ScheduleSlotFactory,
)


class ScheduleActivityListAPITestCase(TimeBasedActivityListAPITestCase, APITestCase):
    url_name = 'schedule-list'
    serializer = ScheduleActivitySerializer
    factory = ScheduleActivityFactory
    fields = TimeBasedActivityListAPITestCase.fields + ['capacity', 'deadline', 'duration', 'is_online']
    attributes = TimeBasedActivityListAPITestCase.attributes + [
        'capacity', 'deadline', 'duration', 'is-online'
    ]

    def setUp(self):
        super().setUp()
        self.defaults = {
            'review': False,
            'initiative': InitiativeFactory.create(status='approved', owner=self.user),
            'theme': ThemeFactory.create(),
            'is_online': True,
            'duration': '02:00',
            'start': date.today() + timedelta(days=10),
            'deadline': date.today() + timedelta(days=20),
        }

    def test_create_over_long_title_returns_400(self):
        self.defaults['title'] = 'ü' * 300

        self.perform_create(user=self.defaults['initiative'].owner)

        self.assertStatus(status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            self.response.json()['errors'][0]['source']['pointer'],
            '/data/attributes/title',
        )

    def test_create_title_at_the_limit_is_accepted(self):
        self.defaults['title'] = 'ü' * 255

        self.perform_create(user=self.defaults['initiative'].owner)

        self.assertStatus(status.HTTP_201_CREATED)


class ScheduleActivityDetailAPITestCase(TimeBasedActivityDetailAPITestCase, APITestCase):
    url_name = 'schedule-detail'
    serializer = ScheduleActivitySerializer
    factory = ScheduleActivityFactory

    fields = TimeBasedActivityDetailAPITestCase.fields + ['capacity', 'deadline', 'duration', 'is_online']
    attributes = TimeBasedActivityDetailAPITestCase.attributes + [
        'capacity', 'deadline', 'duration', 'is-online'
    ]

    defaults = dict(
        TimeBasedActivityDetailAPITestCase.defaults,
        **{
            'start': date.today() + timedelta(days=10),
            'deadline': date.today() + timedelta(days=20),
        }
    )


class TeamScheduleActivityDetailAPITestCase(TimeBasedActivityDetailAPITestCase, APITestCase):
    url_name = 'schedule-detail'
    serializer = ScheduleActivitySerializer
    factory = ScheduleActivityFactory

    fields = TimeBasedActivityDetailAPITestCase.fields + ['capacity', 'deadline', 'duration', 'is_online']
    attributes = TimeBasedActivityDetailAPITestCase.attributes + [
        'capacity', 'deadline', 'duration', 'is-online'
    ]

    defaults = dict(
        TimeBasedActivityDetailAPITestCase.defaults,
        **{
            'start': date.today() + timedelta(days=10),
            'deadline': date.today() + timedelta(days=20),
            "team_activity": "teams",
        }
    )

    def test_get_team_participant_limit(self):
        self.model.team_participant_limit = 6
        self.model.save()

        self.perform_get(user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('team_participant_limit', 6)

    def test_update_team_participant_limit(self):
        self.perform_update({'team_participant_limit': 4}, user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('team_participant_limit', 4)
        self.model.refresh_from_db()
        self.assertEqual(self.model.team_participant_limit, 4)

    def test_clear_team_participant_limit(self):
        self.model.team_participant_limit = 6
        self.model.save()

        self.perform_update({'team_participant_limit': None}, user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('team_participant_limit', None)

    def test_get_teams_with_own_participant_limit(self):
        TeamFactory.create(activity=self.model, status='accepted', participant_limit=10)
        TeamFactory.create(activity=self.model, status='scheduled', participant_limit=0)
        TeamFactory.create(activity=self.model, status='accepted', participant_limit=None)

        self.perform_get(user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('teams_with_own_participant_limit', 2)

    def test_get_teams_with_own_participant_limit_ignores_inactive_teams(self):
        for team_status in ['rejected', 'withdrawn', 'cancelled', 'removed']:
            TeamFactory.create(activity=self.model, status=team_status, participant_limit=10)

        self.perform_get(user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('teams_with_own_participant_limit', 0)

    def test_get_teams_with_own_participant_limit_ignores_other_activities(self):
        TeamFactory.create(
            activity=ScheduleActivityFactory.create(team_activity='teams'),
            status='accepted',
            participant_limit=10
        )

        self.perform_get(user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('teams_with_own_participant_limit', 0)

    def test_update_teams_with_own_participant_limit_is_read_only(self):
        self.perform_update({'teams_with_own_participant_limit': 3}, user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('teams_with_own_participant_limit', 0)

    def test_update_open_activity_negative_team_participant_limit(self):
        ScheduleActivity.objects.filter(pk=self.model.pk).update(status='open')

        self.perform_update({'team_participant_limit': -1}, user=self.model.owner)

        self.assertStatus(status.HTTP_400_BAD_REQUEST)

    def test_update_open_activity_team_participant_limit_of_one(self):
        ScheduleActivity.objects.filter(pk=self.model.pk).update(status='open')

        self.perform_update({'team_participant_limit': 1}, user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.model.refresh_from_db()
        self.assertEqual(self.model.team_participant_limit, 1)

    def test_update_open_activity_zero_team_participant_limit_is_rejected(self):
        ScheduleActivity.objects.filter(pk=self.model.pk).update(status='open')

        self.perform_update({'team_participant_limit': 0}, user=self.model.owner)

        self.assertStatus(status.HTTP_400_BAD_REQUEST)
        self.model.refresh_from_db()
        self.assertIsNone(self.model.team_participant_limit)

    def test_update_draft_zero_team_participant_limit_is_rejected(self):
        self.perform_update({'team_participant_limit': 0}, user=self.model.owner)

        self.assertStatus(status.HTTP_400_BAD_REQUEST)
        self.model.refresh_from_db()
        self.assertIsNone(self.model.team_participant_limit)

    def test_update_draft_negative_team_participant_limit(self):
        self.perform_update({'team_participant_limit': -1}, user=self.model.owner)

        self.assertStatus(status.HTTP_400_BAD_REQUEST)
        self.model.refresh_from_db()
        self.assertIsNone(self.model.team_participant_limit)

    def create_team(self, size, **kwargs):
        team = TeamFactory.create(activity=self.model, **kwargs)
        members_besides_captain = size - 1
        TeamMemberFactory.create_batch(members_besides_captain, team=team)
        return team

    def test_get_largest_team_size(self):
        self.create_team(1)
        self.create_team(3)

        self.perform_get(user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('largest_team_size', 3)

    def test_get_largest_team_size_initiative_activity_manager(self):
        manager = BlueBottleUserFactory.create()
        self.model.initiative.activity_managers.add(manager)
        self.create_team(3)

        self.perform_get(user=manager)

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('largest_team_size', 3)

    def test_get_largest_team_size_other_user(self):
        self.create_team(3)

        self.perform_get(user=BlueBottleUserFactory.create())

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('largest_team_size', None)

    def test_get_largest_team_size_anonymous(self):
        self.create_team(3)

        self.perform_get()

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('largest_team_size', None)

    def test_get_largest_team_size_staff(self):
        self.create_team(3)

        self.perform_get(user=BlueBottleUserFactory.create(is_staff=True))

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('largest_team_size', 3)

    def test_get_largest_team_size_individual_activity(self):
        self.create_team(3)
        ScheduleActivity.objects.filter(pk=self.model.pk).update(team_activity='individuals')

        self.perform_get(user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('largest_team_size', None)

    def test_get_largest_team_size_includes_full_teams(self):
        self.model.team_participant_limit = 2
        self.model.save()
        team = self.create_team(2)
        team.refresh_from_db()
        self.assertEqual(team.status, 'full')
        self.create_team(1)

        self.perform_get(user=self.model.owner)

        self.assertAttribute('largest_team_size', 2)

    def test_get_largest_team_size_without_teams(self):
        self.perform_get(user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('largest_team_size', 0)

    def test_get_largest_team_size_ignores_teams_with_own_limit(self):
        self.create_team(1)
        self.create_team(3, participant_limit=10)

        self.perform_get(user=self.model.owner)

        self.assertAttribute('largest_team_size', 1)

    def test_get_largest_team_size_ignores_inactive_teams(self):
        self.create_team(1)
        self.create_team(3, status='cancelled')

        self.perform_get(user=self.model.owner)

        self.assertAttribute('largest_team_size', 1)

    def test_get_largest_team_size_ignores_inactive_members(self):
        team = self.create_team(1)
        TeamMemberFactory.create_batch(2, team=team, status='withdrawn')

        self.perform_get(user=self.model.owner)

        self.assertAttribute('largest_team_size', 1)

    def test_get_team_member(self):
        user = BlueBottleUserFactory.create()
        team = TeamFactory.create(activity=self.model)
        team_member = TeamMemberFactory.create(
            user=user,
            team=team
        )
        TeamFactory.create(activity=self.model)
        TeamMemberFactory.create(team=team)

        self.perform_get(user=user)

        contributors_link = self.response.json()['data']['relationships']['contributors']['links']['my']
        self.assertEqual(
            contributors_link['meta']['count'],
            1
        )

        teams_link = self.response.json()['data']['relationships']['teams']['links']['my']
        self.assertEqual(
            teams_link['meta']['count'],
            1
        )

        response = self.client.get(contributors_link['href'], user=user)
        self.assertEqual(
            response.json()['meta']['pagination']['count'], 1
        )
        self.assertEqual(
            response.json()['data'][0]['id'],
            str(team_member.participants.get().pk)
        )

    def test_get_team_captain(self):
        user = BlueBottleUserFactory.create()
        team = TeamFactory.create(activity=self.model, user=user)

        TeamFactory.create(activity=self.model)

        self.perform_get(user=user)

        contributors_link = self.response.json()['data']['relationships']['contributors']['links']['my']
        self.assertEqual(
            contributors_link['meta']['count'],
            1
        )

        teams_link = self.response.json()['data']['relationships']['teams']['links']['owned']
        self.assertEqual(
            teams_link['meta']['count'],
            1
        )

        response = self.client.get(teams_link['href'], user=user)
        self.assertEqual(
            response.json()['meta']['pagination']['count'], 1
        )
        self.assertEqual(
            response.json()['data'][0]['id'],
            str(team.pk)
        )

    def get_team_links(self):
        self.perform_get(user=BlueBottleUserFactory.create())
        return self.response.json()['data']['relationships']['teams']['links']

    def get_team_ids(self, link):
        return [team['id'] for team in self.client.get(link['href']).json()['data']]

    def test_get_unscheduled_full_team(self):
        team = TeamFactory.create(activity=self.model, participant_limit=1)
        team.refresh_from_db()
        self.assertEqual(team.status, 'full')

        links = self.get_team_links()

        self.assertEqual(links['unscheduled']['meta']['count'], 1)
        self.assertEqual(self.get_team_ids(links['unscheduled']), [str(team.pk)])
        self.assertEqual(links['scheduled']['meta']['count'], 0)
        self.assertEqual(self.get_team_ids(links['scheduled']), [])
        self.assertEqual(links['active']['meta']['count'], 0)
        self.assertEqual(self.get_team_ids(links['active']), [])

    def test_get_scheduled_full_team(self):
        team = TeamFactory.create(activity=self.model, participant_limit=1)
        slot = team.slots.get()
        slot.start = now() + timedelta(days=1)
        slot.duration = timedelta(hours=2)
        slot.is_online = True
        slot.save()
        team.refresh_from_db()
        self.assertEqual(team.status, 'full')

        links = self.get_team_links()

        self.assertEqual(links['scheduled']['meta']['count'], 1)
        self.assertEqual(self.get_team_ids(links['scheduled']), [str(team.pk)])
        self.assertEqual(links['active']['meta']['count'], 1)
        self.assertEqual(self.get_team_ids(links['active']), [str(team.pk)])
        self.assertEqual(links['unscheduled']['meta']['count'], 0)
        self.assertEqual(self.get_team_ids(links['unscheduled']), [])


class ScheduleActivityTransitionListAPITestCase(TimeBasedActivityTransitionListAPITestCase, APITestCase):
    url_name = 'schedule-transition-list'
    serializer = ScheduleTransitionSerializer
    activity_factory = ScheduleActivityFactory
    fields = ['resource', 'transition']

    defaults = dict(
        TimeBasedActivityDetailAPITestCase.defaults,
        **{
            'start': date.today() + timedelta(days=10),
            'deadline': date.today() + timedelta(days=20),
        }
    )


class ScheduleRegistrationListAPITestCase(TimeBasedRegistrationListAPITestCase, APITestCase):
    url_name = 'schedule-registration-list'
    serializer = ScheduleRegistrationSerializer
    factory = ScheduleRegistrationFactory
    activity_factory = ScheduleActivityFactory

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }


class ScheduleRegistrationRelatedListAPITestCase(TimeBasedRegistrationRelatedAPIListTestCase, APITestCase):
    url_name = 'related-schedule-registrations'
    serializer = ScheduleRegistrationSerializer
    factory = ScheduleRegistrationFactory
    activity_factory = ScheduleActivityFactory

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }


class ScheduleRegistrationDetailAPITestCase(TimeBasedRegistrationDetailAPITestCase, APITestCase):
    url_name = 'schedule-registration-detail'
    serializer = ScheduleRegistrationSerializer
    factory = ScheduleRegistrationFactory
    activity_factory = ScheduleActivityFactory

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }


class ScheduleRegistrationTransitionListAPITestCase(TimeBasedRegistrationTransitionListAPITestCase, APITestCase):
    url_name = 'schedule-registration-transitions'
    serializer = ScheduleRegistrationTransitionSerializer

    factory = ScheduleRegistrationFactory
    activity_factory = ScheduleActivityFactory


class ScheduleParticipantRelatedListAPITestCase(TimeBasedParticipantRelatedListAPITestCase, APITestCase):
    url_name = 'schedule-participants'
    serializer = ScheduleParticipantSerializer
    factory = ScheduleParticipantFactory

    activity_factory = ScheduleActivityFactory

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }


class ScheduleParticipantListAPITestCase(APITestCase):
    url_name = 'schedule-participant-create'
    serializer = ScheduleParticipantSerializer
    factory = ScheduleParticipantFactory
    fields = ['activity']

    def setUp(self):
        super().setUp()
        self.activity = ScheduleActivityFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            review=False,
            start=date.today() + timedelta(days=10),
            deadline=date.today() + timedelta(days=20),
        )
        self.url = reverse(self.url_name)
        self.defaults = {
            'activity': self.activity,
        }

    def test_create(self):
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertIncluded('activity')
        self.assertIncluded('user')
        self.assertEqual(self.model.user, self.user)
        self.assertIsNotNone(self.model.registration)

    def test_create_by_email_owner(self):
        participant_user = BlueBottleUserFactory.create()
        data = self.data
        data['data']['attributes'] = {
            'email': participant_user.email,
            'send_messages': False,
        }
        self.perform_create(user=self.activity.owner, data=data)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertEqual(self.model.user, participant_user)
        self.assertIsNotNone(self.model.registration)
        self.assertEqual(self.model.registration.status, 'accepted')

    def test_create_anonymous(self):
        self.perform_create()
        self.assertStatus(status.HTTP_401_UNAUTHORIZED)


class ScheduleParticipantDetailAPITestCase(TimeBasedParticipantDetailAPITestCase, APITestCase):
    url_name = 'schedule-participant-detail'
    serializer = ScheduleParticipantSerializer
    factory = ScheduleParticipantFactory
    activity_factory = ScheduleActivityFactory

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }

    def test_patch_slot(self):
        self.model = self.participant
        new_slot = ScheduleSlotFactory.create(activity=self.activity)
        current_user = self.model.user
        self.perform_update(
            {'slot': new_slot},
            user=self.activity.owner
        )

        self.assertStatus(status.HTTP_200_OK)

        self.assertEqual(self.model.user, current_user)
        self.assertEqual(self.model.slot, new_slot)


class ScheduleParticipantTransitionListAPITestCase(TimeBasedParticipantTransitionListAPITestCase, APITestCase):
    url_name = 'schedule-participant-transitions'
    serializer = ScheduleParticipantTransitionSerializer

    factory = ScheduleParticipantFactory
    activity_factory = ScheduleActivityFactory

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }

    transition = 'remove'
    target_status = 'removed'


class ScheduleSlotDetailAPITestCase(APITestCase):
    url_name = 'schedule-slot-detail'
    serializer = ScheduleSlotSerializer
    factory = ScheduleSlotFactory

    fields = []
    attributes = [
        'start', 'duration'
    ]

    defaults = {}

    def setUp(self):
        super().setUp()
        self.manager = BlueBottleUserFactory.create()
        self.admin = BlueBottleUserFactory.create(is_staff=True)
        self.user = BlueBottleUserFactory.create()
        self.participant_user = BlueBottleUserFactory.create()
        self.activity = ScheduleActivityFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            review=False,
            owner=self.manager,
        )
        registration = ScheduleRegistrationFactory.create(
            activity=self.activity,
            user=self.participant_user,
        )
        self.participant = registration.participants.first()
        self.contribution = self.participant.contributions.first()
        self.model = self.participant.slot
        self.url = reverse(self.url_name, args=(self.model.pk,))

    def test_set_date_activity_manager(self):
        self.assertResourceStatus(self.contribution, 'new')
        self.assertResourceStatus(self.participant, 'new')
        start = (date.today() + timedelta(days=10)).strftime('%Y-%m-%d %H:00:00')
        self.perform_update({'start': start, 'duration': '4:0:0'}, user=self.manager)
        self.assertStatus(status.HTTP_200_OK)
        self.assertResourceStatus(self.participant, 'scheduled')
        self.assertResourceStatus(self.contribution, 'new')
        start = (date.today() - timedelta(days=10)).strftime('%Y-%m-%d %H:00:00')
        self.perform_update({'start': start, 'duration': '4:0:0'}, user=self.manager)
        self.assertStatus(status.HTTP_200_OK)
        self.assertResourceStatus(self.participant, 'succeeded')
        self.assertResourceStatus(self.contribution, 'succeeded')

    def test_set_date_admin(self):
        start = (date.today() + timedelta(days=10)).strftime('%Y-%m-%d %H:00:00')
        self.perform_update({'start': start, 'duration': '4:0:0'}, user=self.admin)
        self.assertStatus(status.HTTP_200_OK)

    def test_set_date_participant(self):
        start = (date.today() + timedelta(days=10)).strftime('%Y-%m-%d %H:00:00')
        self.perform_update({'start': start, 'duration': '4:0:0'}, user=self.participant_user)
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_set_date_user(self):
        start = (date.today() + timedelta(days=10)).strftime('%Y-%m-%d %H:00:00')
        self.perform_update({'start': start, 'duration': '4:0:0'}, user=self.user)
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_ical_download(self):
        start = (date.today() + timedelta(days=10)).strftime("%Y-%m-%d %H:00:00")
        self.perform_update(
            {"start": start, "duration": "4:0:0", "is_online": True}, user=self.admin
        )

        ical_response = self.client.get(
            self.response.json()["data"]["attributes"]["links"]["ical"],
        )

        calendar = icalendar.Calendar.from_ical(ical_response.content)

        for ical_event in calendar.walk("vevent"):
            self.assertAlmostEqual(
                ical_event["dtstart"].dt, self.model.start, delta=timedelta(seconds=10)
            )
            self.assertAlmostEqual(
                ical_event["dtend"].dt,
                self.model.start + self.model.duration,
                delta=timedelta(seconds=10),
            )

            self.assertEqual(str(ical_event["summary"]), self.activity.title)
            self.assertEqual(ical_event["url"], self.model.get_absolute_url())
            self.assertEqual(
                ical_event["organizer"], "MAILTO:{}".format(self.activity.owner.email)
            )


class ScheduleActivityExportTestCase(TimeBasedActivityAPIExportTestCase, APITestCase):
    factory = ScheduleActivityFactory
    participant_factory = ScheduleParticipantFactory
    url_name = 'schedule-detail'

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }

    def test_get(self):
        for participant in self.participants:
            participant.slot.start = now() + timedelta(days=10)
            participant.slot.save()

        self.perform_get(user=self.activity.owner)

        self.assertStatus(status.HTTP_200_OK)

        workbook = load_workbook(filename=BytesIO(self.response.content))
        self.assertEqual(len(workbook.worksheets), 1)

        sheet = workbook.get_active_sheet()

        self.assertEqual(
            tuple(sheet.values)[0],
            ('Email', 'Name', 'Registration Date', 'Start', 'Status', 'Registration answer',)
        )


class TeamScheduleActivityExportTestCase(
    TimeBasedActivityAPIExportTestCase, APITestCase
):
    factory = ScheduleActivityFactory
    participant_factory = TeamFactory
    url_name = "schedule-detail"

    activity_defaults = {
        "start": date.today() + timedelta(days=10),
        "deadline": date.today() + timedelta(days=20),
        "team_activity": "teams",
    }

    def test_get(self):
        for team in self.participants:
            slot = team.slots.first()
            slot.start = now() + timedelta(days=10)
            slot.save()

        self.perform_get(user=self.activity.owner)

        self.assertStatus(status.HTTP_200_OK)

        workbook = load_workbook(filename=BytesIO(self.response.content))
        self.assertEqual(len(workbook.worksheets), self.activity.teams.count() + 1)

        sheet = workbook.get_active_sheet()

        self.assertEqual(len(tuple(sheet.values)), self.activity.teams.count() + 1)

        self.assertEqual(
            tuple(sheet.values)[0],
            (
                "Captain email",
                "Captain name",
                "Registration Date",
                "Start",
                "Status",
                "Registration answer",
            ),
        )

        for sheet in workbook.worksheets[1:]:
            self.assertEqual(
                tuple(sheet.values)[0],
                (
                    "Email",
                    "Name",
                    "Registration Date",
                    "Start",
                    "Status",
                    "Is captain",
                ),
            )

    def test_export_teams_with_duplicate_names(self):
        team_name = "Team Justine Broekhuizen"
        self.participants[0].name = team_name
        self.participants[0].save()
        self.participants[1].name = team_name
        self.participants[1].save()

        self.perform_get(user=self.activity.owner)
        self.assertStatus(status.HTTP_200_OK)

        workbook = load_workbook(filename=BytesIO(self.response.content))
        team_sheet_titles = [sheet.title for sheet in workbook.worksheets[1:]]

        self.assertEqual(len(workbook.worksheets), len(self.participants) + 1)
        self.assertEqual(
            len(team_sheet_titles),
            len({title.lower() for title in team_sheet_titles}),
        )
        self.assertIn(team_name, team_sheet_titles)
