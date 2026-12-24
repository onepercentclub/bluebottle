import json

from django.core import mail
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from bluebottle.initiatives.tests.factories import InitiativeFactory
from bluebottle.members.models import Member, MemberPlatformSettings
from bluebottle.notifications.models import ActivityMessageTemplate, Message
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.utils import APITestCase
from bluebottle.time_based.models import Team
from bluebottle.time_based.serializers.teams import TeamSerializer, TeamMemberSerializer
from bluebottle.time_based.tests.factories import (
    ScheduleActivityFactory, TeamFactory, TeamMemberFactory
)


class FullTeamErrorMixin:
    def assertFullError(self):
        self.assertIn(
            {'code': 'full', 'detail': 'Team is full'},
            [
                {'code': error.get('code'), 'detail': error.get('detail')}
                for error in self.response.json()['errors']
            ]
        )


class TeamDetailAPIViewTestCase(APITestCase):

    serializer = TeamSerializer
    fields = [
        'id', 'name', 'status', 'user'
    ]
    defaults = {}
    model = Team

    def setUp(self):
        super().setUp()
        self.captain = BlueBottleUserFactory.create()
        self.manager = BlueBottleUserFactory.create()
        self.user = BlueBottleUserFactory.create()

        self.activity = ScheduleActivityFactory.create(
            team_activity='teams',
            owner=self.manager
        )
        self.team = TeamFactory.create(
            user=self.captain,
            activity=self.activity
        )
        self.url = reverse('team-detail', args=(self.team.pk,))

    def test_manager_captain_email(self):
        self.perform_get(self.manager)
        self.assertAttribute('captain-email', self.captain.email)

    def test_user_captain_email(self):
        self.perform_get(self.user)
        self.assertAttribute('captain-email', None)

    def fill_team(self):
        self.team.participant_limit = 1
        self.team.save()

    def get_with_invite_code(self, user, invite_code):
        self.perform_get(user, query={'invite_code': str(invite_code)})

    def test_invitee_of_full_team_captain_email(self):
        self.fill_team()
        self.get_with_invite_code(self.user, self.team.invite_code)
        self.assertAttribute('captain-email', self.captain.email)

    def test_anonymous_invitee_of_full_team_captain_email(self):
        self.fill_team()
        self.get_with_invite_code(None, self.team.invite_code)
        self.assertStatus(200)
        self.assertAttribute('captain-email', self.captain.email)

    def test_anonymous_invitee_of_full_team_on_closed_platform(self):
        self.fill_team()
        with self.closed_site():
            self.get_with_invite_code(None, self.team.invite_code)
        self.assertStatus(401)
        self.assertNotContains(self.response, self.captain.email, status_code=401)

    def test_full_team_captain_email_hidden_without_invite_code(self):
        self.fill_team()
        self.perform_get(self.user)
        self.assertAttribute('captain-email', None)

    def test_full_team_captain_email_hidden_with_other_invite_code(self):
        self.fill_team()
        other_team = TeamFactory.create(activity=self.activity)
        self.get_with_invite_code(self.user, other_team.invite_code)
        self.assertAttribute('captain-email', None)

    def test_invitee_of_open_team_captain_email_hidden(self):
        self.get_with_invite_code(self.user, self.team.invite_code)
        self.assertAttribute('captain-email', None)

    def patch_team(self, user, attributes):
        self.response = self.client.patch(
            self.url,
            json.dumps({'data': {
                'type': 'contributors/time-based/teams',
                'id': str(self.team.pk),
                'attributes': attributes,
            }}),
            user=user
        )
        self.team.refresh_from_db()

    def test_status_without_limit(self):
        self.perform_get(self.user)
        self.assertEqual(self.response.json()['data']['meta']['current-status']['value'], 'accepted')

    def test_status_full_with_only_the_captain(self):
        self.team.participant_limit = 1
        self.team.save()

        self.perform_get(self.user)
        self.assertEqual(self.response.json()['data']['meta']['current-status']['value'], 'full')

    def test_capacity_without_limit(self):
        self.perform_get(self.user)
        self.assertAttribute('participant-count', 1)
        self.assertAttribute('effective-participant-limit', None)

    def test_capacity_with_team_limit(self):
        self.team.participant_limit = 3
        self.team.save()
        TeamMemberFactory.create(team=self.team)

        self.perform_get(self.user)
        self.assertAttribute('participant-count', 2)
        self.assertAttribute('effective-participant-limit', 3)

    def test_capacity_with_activity_default(self):
        self.activity.team_participant_limit = 2
        self.activity.save()
        TeamMemberFactory.create(team=self.team)

        self.perform_get(self.user)
        self.assertAttribute('participant-count', 2)
        self.assertAttribute('effective-participant-limit', 2)

    def test_capacity_ignores_withdrawn_members(self):
        self.team.participant_limit = 2
        self.team.save()
        member = TeamMemberFactory.create(team=self.team)
        member.states.withdraw(save=True)

        self.perform_get(self.user)
        self.assertAttribute('participant-count', 1)

    def test_participant_limit_defaults_to_none(self):
        self.perform_get(self.manager)
        self.assertAttribute('participant-limit', None)

    def test_manager_sets_participant_limit(self):
        self.patch_team(self.manager, {'participant-limit': 4})

        self.assertEqual(self.response.status_code, 200)
        self.assertEqual(self.team.participant_limit, 4)
        self.assertAttribute('participant-limit', 4)

    def test_manager_sets_participant_limit_with_activity_default(self):
        self.activity.team_participant_limit = 10
        self.activity.save()

        self.patch_team(self.manager, {'participant-limit': 4})

        self.assertEqual(self.response.status_code, 200)
        self.assertEqual(self.team.participant_limit, 4)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.team_participant_limit, 10)

    def test_manager_clears_participant_limit(self):
        self.team.participant_limit = 4
        self.team.save()

        self.patch_team(self.manager, {'participant-limit': None})

        self.assertEqual(self.response.status_code, 200)
        self.assertIsNone(self.team.participant_limit)

    def test_participant_limit_only_applies_to_that_team(self):
        other_team = TeamFactory.create(activity=self.activity)

        self.patch_team(self.manager, {'participant-limit': 4})

        other_team.refresh_from_db()
        self.assertIsNone(other_team.participant_limit)

    def test_staff_sets_participant_limit(self):
        staff = BlueBottleUserFactory.create(is_staff=True)

        self.patch_team(staff, {'participant-limit': 4})

        self.assertEqual(self.response.status_code, 200)
        self.assertEqual(self.team.participant_limit, 4)

    def test_manager_sets_participant_limit_of_one(self):
        self.patch_team(self.manager, {'participant-limit': 1})

        self.assertEqual(self.response.status_code, 200)
        self.assertEqual(self.team.participant_limit, 1)

    def test_zero_participant_limit_is_rejected(self):
        self.patch_team(self.manager, {'participant-limit': 0})

        self.assertEqual(self.response.status_code, 400)
        self.assertIsNone(self.team.participant_limit)

    def test_negative_participant_limit_is_rejected(self):
        self.patch_team(self.manager, {'participant-limit': -1})

        self.assertEqual(self.response.status_code, 400)
        self.assertIsNone(self.team.participant_limit)

    def test_captain_participant_limit_is_ignored(self):
        self.patch_team(self.captain, {'participant-limit': 4})

        self.assertEqual(self.response.status_code, 200)
        self.assertIsNone(self.team.participant_limit)

    def test_captain_zero_participant_limit_is_rejected(self):
        self.patch_team(self.captain, {'participant-limit': 0})

        self.assertEqual(self.response.status_code, 400)
        self.assertIsNone(self.team.participant_limit)

    def test_captain_can_update_team_with_stale_participant_limit(self):
        self.team.participant_limit = 6
        self.team.save()

        self.patch_team(self.captain, {'name': 'The A-team', 'participant-limit': 4})

        self.assertEqual(self.response.status_code, 200)
        self.assertEqual(self.team.name, 'The A-team')
        self.assertEqual(self.team.participant_limit, 6)

    def assertCanSetParticipantLimit(self, user, expected):
        self.perform_get(user)
        self.assertEqual(
            self.response.json()['data']['meta']['can-set-participant-limit'],
            expected
        )

    def test_manager_can_set_participant_limit(self):
        self.assertCanSetParticipantLimit(self.manager, True)

    def test_initiative_activity_manager_can_set_participant_limit(self):
        self.activity.initiative.activity_managers.add(self.user)
        self.assertCanSetParticipantLimit(self.user, True)

    def test_staff_can_set_participant_limit(self):
        self.assertCanSetParticipantLimit(BlueBottleUserFactory.create(is_staff=True), True)

    def test_captain_cannot_set_participant_limit(self):
        self.assertCanSetParticipantLimit(self.captain, False)

    def test_other_user_cannot_set_participant_limit(self):
        self.assertCanSetParticipantLimit(self.user, False)

    def test_captain_can_update_team_with_unchanged_participant_limit(self):
        self.team.participant_limit = 4
        self.team.save()

        self.patch_team(self.captain, {'name': 'The A-team', 'participant-limit': 4})

        self.assertEqual(self.response.status_code, 200)
        self.assertEqual(self.team.name, 'The A-team')
        self.assertEqual(self.team.participant_limit, 4)


class RelatedTeamListAPIViewTestCase(APITestCase):
    serializer = TeamSerializer
    model = Team

    def setUp(self):
        super().setUp()
        self.user = BlueBottleUserFactory.create()
        self.activity = ScheduleActivityFactory.create(team_activity='teams')
        self.activity.team_participant_limit = 3
        self.activity.save()
        self.teams = TeamFactory.create_batch(3, activity=self.activity)
        TeamMemberFactory.create_batch(2, team=self.teams[0])
        withdrawn = TeamMemberFactory.create(team=self.teams[1])
        withdrawn.states.withdraw(save=True)
        self.url = reverse('related-teams', args=(self.activity.pk,))

    def get_attributes(self):
        return {
            resource['id']: resource['attributes']
            for resource in self.response.json()['data']
        }

    def test_capacity(self):
        self.perform_get(self.user)
        self.assertStatus(200)
        attributes = self.get_attributes()

        full = attributes[str(self.teams[0].pk)]
        self.assertEqual(full['participant-count'], 3)
        self.assertEqual(full['effective-participant-limit'], 3)

        for team in self.teams[1:]:
            self.assertEqual(attributes[str(team.pk)]['participant-count'], 1)

    def test_included_activity_has_no_largest_team_size(self):
        self.perform_get(self.activity.owner)
        self.assertStatus(200)

        activity = next(
            resource for resource in self.response.json()['included']
            if resource['type'] == 'activities/time-based/schedules'
        )
        self.assertIsNone(activity['attributes']['largest-team-size'])

    def test_counts_participants_in_one_query(self):
        with CaptureQueriesContext(connection) as queries:
            self.perform_get(self.user)

        active_member_queries = [
            query for query in queries.captured_queries
            if '"time_based_teammember"' in query['sql'] and "'active'" in query['sql']
        ]
        self.assertEqual(len(active_member_queries), 1)


class TeamListAPIViewTestCase(APITestCase):
    serializer = TeamSerializer
    model = Team

    def setUp(self):
        super().setUp()
        self.captain = BlueBottleUserFactory.create()
        initiative = InitiativeFactory.create(status='approved')
        self.activity = ScheduleActivityFactory.create(
            team_activity='teams',
            initiative=initiative,
            review=False,
        )
        self.activity.states.publish(save=True)
        ActivityMessageTemplate.objects.create(
            activity=self.activity,
            action='join',
            body_html=json.dumps({'html': '<p>Bring your own lunch</p>', 'delta': ''}),
            insert_method='append',
        )
        self.url = reverse('team-list')

    def register(self):
        data = {
            'data': {
                'type': 'contributors/time-based/team-schedule-registrations',
                'relationships': {
                    'activity': {
                        'data': {'id': str(self.activity.pk), 'type': 'activities/time-based/schedules'}
                    }
                }
            }
        }
        response = self.client.post(
            reverse('team-schedule-registration-list'),
            json.dumps(data),
            HTTP_AUTHORIZATION="JWT {0}".format(self.captain.get_jwt_token())
        )
        self.assertEqual(response.status_code, 201)

    def create_team(self, name):
        self.perform_create(
            user=self.captain,
            data={
                'data': {
                    'type': 'contributors/time-based/teams',
                    'attributes': {'name': name},
                    'relationships': {
                        'activity': {
                            'data': {'id': str(self.activity.pk), 'type': 'activities/time-based/schedules'}
                        }
                    }
                }
            }
        )
        self.assertStatus(201)

    def welcome_mails(self):
        subject = 'Your team has joined "{}"'.format(self.activity.title)
        return [message for message in mail.outbox if message.subject == subject]

    def test_create_first_team(self):
        mail.outbox = []
        self.register()
        self.create_team('First team')

        welcome_mails = self.welcome_mails()
        self.assertEqual(len(welcome_mails), 1)
        self.assertEqual(welcome_mails[0].to, [self.captain.email])
        self.assertIn('Bring your own lunch', welcome_mails[0].body)

    def test_create_team_without_participant_limit(self):
        self.register()
        self.create_team('First team')

        self.assertIsNone(self.model.participant_limit)

    def test_captain_participant_limit_is_ignored_when_creating_team(self):
        self.register()
        self.perform_create(
            user=self.captain,
            data={
                'data': {
                    'type': 'contributors/time-based/teams',
                    'attributes': {'name': 'First team', 'participant-limit': 4},
                    'relationships': {
                        'activity': {
                            'data': {'id': str(self.activity.pk), 'type': 'activities/time-based/schedules'}
                        }
                    }
                }
            }
        )

        self.assertStatus(201)
        self.assertIsNone(self.model.participant_limit)

    def test_create_second_team(self):
        mail.outbox = []
        self.register()
        self.create_team('First team')
        first_team = self.model
        TeamMemberFactory.create(team=first_team)

        self.create_team('Second team')
        second_team = self.model
        TeamMemberFactory.create(team=second_team)

        self.assertEqual(second_team.registration, first_team.registration)
        welcome_mails = self.welcome_mails()
        self.assertEqual(len(welcome_mails), 2)
        for message in welcome_mails:
            self.assertEqual(message.to, [self.captain.email])
            self.assertIn('Bring your own lunch', message.body)

    def test_create_second_team_review(self):
        self.activity.review = True
        self.activity.save()

        self.register()
        self.create_team('First team')
        mail.outbox = []

        self.create_team('Second team')

        self.assertEqual(len(self.welcome_mails()), 0)

    def test_create_second_team_by_staff(self):
        self.register()
        self.create_team('First team')
        mail.outbox = []
        Message.objects.all().delete()

        staff = BlueBottleUserFactory.create(is_staff=True)
        team = TeamFactory.build(user=self.captain, activity=self.activity)
        team.execute_triggers(user=staff, send_messages=True)
        team.save()

        self.assertEqual(len(self.welcome_mails()), 0)

    def test_create_second_team_first_added_by_admin(self):
        TeamFactory.create(user=self.captain, activity=self.activity)
        mail.outbox = []
        Message.objects.all().delete()

        self.create_team('Second team')

        welcome_mails = self.welcome_mails()
        self.assertEqual(len(welcome_mails), 1)
        self.assertEqual(welcome_mails[0].to, [self.captain.email])


class TeamMemberListAPIViewTestCase(FullTeamErrorMixin, APITestCase):
    serializer = TeamMemberSerializer

    def setUp(self):
        super().setUp()
        self.manager = BlueBottleUserFactory.create()
        self.captain = BlueBottleUserFactory.create()
        self.existing_member = BlueBottleUserFactory.create(email='existing.member@example.com')
        self.activity = ScheduleActivityFactory.create(
            team_activity='teams',
            owner=self.manager
        )
        self.team = TeamFactory.create(
            user=self.captain,
            activity=self.activity
        )

        self.other_team = TeamFactory.create(
            user=self.captain,
            activity=self.activity
        )
        self.url = reverse('team-member-list')

    def test_sign_up(self):
        data = {
            'data': {
                'attributes': {
                    'invite-code': self.team.invite_code,
                },
                'type': 'contributors/time-based/team-members',
                'relationships': {
                    'team': {
                        'data': {
                            'id': str(self.team.pk),
                            'type': 'contributors/time-based/teams'
                        }
                    }
                }
            }
        }

        self.perform_create(user=self.existing_member, data=data)
        self.assertStatus(201)

        self.assertEqual(self.model.user, self.existing_member)
        self.assertEqual(self.model.team, self.team)

    def test_sign_up_same_team_twice(self):
        self.test_sign_up()

        data = {
            'data': {
                'attributes': {
                    'invite-code': self.team.invite_code,
                },
                'type': 'contributors/time-based/team-members',
                'relationships': {
                    'team': {
                        'data': {
                            'id': str(self.team.pk),
                            'type': 'contributors/time-based/teams'
                        }
                    }
                }
            }
        }

        self.perform_create(user=self.existing_member, data=data)
        self.assertStatus(400)

    def test_sign_up_other_team(self):
        self.test_sign_up()
        data = {
            'data': {
                'attributes': {
                    'invite-code': self.other_team.invite_code,
                },
                'type': 'contributors/time-based/team-members',
                'relationships': {
                    'team': {
                        'data': {
                            'id': str(self.other_team.pk),
                            'type': 'contributors/time-based/teams'
                        }
                    }
                }
            }
        }

        self.perform_create(user=self.existing_member, data=data)
        self.assertStatus(201)
        self.assertEqual(
            len(self.activity.registrations.all()), 1
        )
        self.assertEqual(
            len(self.activity.participants.all()), 4
        )
        self.assertEqual(self.model.user, self.existing_member)
        self.assertEqual(self.model.team, self.other_team)

    def sign_up_data(self, team):
        return {
            'data': {
                'attributes': {
                    'invite-code': team.invite_code,
                },
                'type': 'contributors/time-based/team-members',
                'relationships': {
                    'team': {
                        'data': {
                            'id': str(team.pk),
                            'type': 'contributors/time-based/teams'
                        }
                    }
                }
            }
        }

    def test_sign_up_full_team(self):
        self.team.participant_limit = 1
        self.team.save()

        self.perform_create(user=self.existing_member, data=self.sign_up_data(self.team))
        self.assertStatus(400)
        self.assertFullError()
        self.assertFalse(self.team.team_members.filter(user=self.existing_member).exists())

    def test_sign_up_team_with_full_status(self):
        Team.objects.filter(pk=self.team.pk).update(status='full')

        self.perform_create(user=self.existing_member, data=self.sign_up_data(self.team))
        self.assertStatus(400)
        self.assertFullError()

    def test_sign_up_full_team_with_activity_default(self):
        self.activity.team_participant_limit = 1
        self.activity.save()

        self.perform_create(user=self.existing_member, data=self.sign_up_data(self.team))
        self.assertStatus(400)
        self.assertFullError()

    def test_sign_up_team_with_place_left(self):
        self.team.participant_limit = 2
        self.team.save()

        self.perform_create(user=self.existing_member, data=self.sign_up_data(self.team))
        self.assertStatus(201)

    def test_sign_up_team_reopened_after_withdrawal(self):
        self.team.participant_limit = 2
        self.team.save()
        member = TeamMemberFactory.create(team=self.team)
        member.states.withdraw(save=True)

        self.perform_create(user=self.existing_member, data=self.sign_up_data(self.team))
        self.assertStatus(201)

    def test_captain_adds_team_member_to_full_team(self):
        self.team.participant_limit = 1
        self.team.save()
        data = {
            'data': {
                'type': 'contributors/time-based/team-members',
                'attributes': {
                    'email': self.existing_member.email
                },
                'relationships': {
                    'team': {
                        'data': {
                            'id': str(self.team.pk),
                            'type': 'contributors/time-based/teams'
                        }
                    }
                }
            }
        }

        self.perform_create(user=self.captain, data=data)
        self.assertStatus(400)
        self.assertFullError()

    def add_by_email_data(self, email):
        return {
            'data': {
                'type': 'contributors/time-based/team-members',
                'attributes': {
                    'email': email
                },
                'relationships': {
                    'team': {
                        'data': {
                            'id': str(self.team.pk),
                            'type': 'contributors/time-based/teams'
                        }
                    }
                }
            }
        }

    def test_captain_adds_more_team_members_than_fit(self):
        self.team.participant_limit = 3
        self.team.save()
        members = BlueBottleUserFactory.create_batch(3)

        statuses = []
        for member in members:
            self.perform_create(user=self.captain, data=self.add_by_email_data(member.email))
            statuses.append(self.response.status_code)

        self.assertEqual(statuses, [201, 201, 400])
        self.assertFullError()
        self.assertEqual(
            set(self.team.team_members.exclude(user=self.captain).values_list('user', flat=True)),
            {members[0].pk, members[1].pk}
        )
        self.team.refresh_from_db()
        self.assertEqual(self.team.status, 'full')

    def test_captain_adds_team_member_to_team_without_limit(self):
        self.perform_create(user=self.captain, data=self.add_by_email_data(self.existing_member.email))
        self.assertStatus(201)
        self.team.refresh_from_db()
        self.assertNotEqual(self.team.status, 'full')

    def test_captain_adds_unknown_email_to_full_team_on_closed_platform(self):
        MemberPlatformSettings.objects.update(closed=True)
        self.team.participant_limit = 1
        self.team.save()

        self.perform_create(user=self.captain, data=self.add_by_email_data('new.member@example.com'))

        self.assertStatus(400)
        self.assertFullError()
        self.assertFalse(Member.objects.filter(email='new.member@example.com').exists())

    def test_captain_adds_unknown_email_to_team_with_room_on_closed_platform(self):
        MemberPlatformSettings.objects.update(closed=True)
        self.team.participant_limit = 2
        self.team.save()

        self.perform_create(user=self.captain, data=self.add_by_email_data('new.member@example.com'))

        self.assertStatus(201)
        self.assertEqual(self.model.user.email, 'new.member@example.com')

    def test_captain_adds_team_member_locks_the_team(self):
        self.team.participant_limit = 3
        self.team.save()

        with CaptureQueriesContext(connection) as queries:
            self.perform_create(user=self.captain, data=self.add_by_email_data(self.existing_member.email))

        self.assertStatus(201)
        self.assertTrue(
            any(
                'FOR UPDATE' in query['sql'] and Team._meta.db_table in query['sql']
                for query in queries.captured_queries
            )
        )

    def test_add_team_member_by_existing_email(self):
        data = {
            'data': {
                'type': 'contributors/time-based/team-members',
                'attributes': {
                    'email': self.existing_member.email
                },
                'relationships': {
                    'team': {
                        'data': {
                            'id': str(self.team.pk),
                            'type': 'contributors/time-based/teams'
                        }
                    }
                }
            }
        }

        self.perform_create(user=self.captain, data=data)
        self.assertStatus(201)
        self.model.refresh_from_db()
        self.assertEqual(self.model.user, self.existing_member)
        self.assertEqual(self.model.team, self.team)

    def test_activity_owner_can_add_team_member(self):
        data = {
            'data': {
                'type': 'contributors/time-based/team-members',
                'attributes': {
                    'email': self.existing_member.email
                },
                'relationships': {
                    'team': {
                        'data': {
                            'id': str(self.team.pk),
                            'type': 'contributors/time-based/teams'
                        }
                    }
                }
            }
        }

        self.perform_create(user=self.manager, data=data)
        self.assertStatus(201)
        self.model.refresh_from_db()
        self.assertEqual(self.model.user, self.existing_member)
        self.assertEqual(self.model.team, self.team)
        self.assertIn(self.manager, self.activity.owners)
        self.assertNotEqual(self.manager, self.captain)

    def add_member_by_email(self, **attributes):
        data = {
            'data': {
                'type': 'contributors/time-based/team-members',
                'attributes': dict(email=self.existing_member.email, **attributes),
                'relationships': {
                    'team': {
                        'data': {
                            'id': str(self.team.pk),
                            'type': 'contributors/time-based/teams'
                        }
                    }
                }
            }
        }
        mail.outbox = []
        self.perform_create(user=self.captain, data=data)
        self.assertStatus(201)

    def test_add_team_member_without_sending_messages(self):
        self.add_member_by_email(**{'send-messages': False})

        self.assertEqual(self.model.user, self.existing_member)
        self.assertEqual(
            [message for message in mail.outbox if self.existing_member.email in message.to],
            []
        )
        self.assertEqual(len(mail.outbox), 0)

    def test_add_team_member_sending_messages(self):
        self.add_member_by_email(**{'send-messages': True})

        self.assertEqual(self.model.user, self.existing_member)
        subjects = [
            message.subject for message in mail.outbox
            if self.existing_member.email in message.to
        ]
        self.assertEqual(len(subjects), 1)
        self.assertIn("You are now part of", subjects[0])

    def test_add_team_member_sends_messages_by_default(self):
        self.add_member_by_email()

        self.assertTrue(
            any(self.existing_member.email in message.to for message in mail.outbox)
        )


class TeamMemberTransitionAPIViewTestCase(APITestCase):
    def setUp(self):
        super().setUp()
        self.captain = BlueBottleUserFactory.create()
        self.activity = ScheduleActivityFactory.create(team_activity='teams')
        self.team = TeamFactory.create(user=self.captain, activity=self.activity)
        self.team_member = TeamMemberFactory.create(team=self.team)
        self.team_member.states.withdraw(save=True)
        self.url = reverse('team-member-transition-list')

    def transition(self, user, transition):
        self.response = self.client.post(
            self.url,
            json.dumps({'data': {
                'type': 'contributors/time-based/team-member-transitions',
                'attributes': {'transition': transition},
                'relationships': {
                    'resource': {
                        'data': {
                            'type': 'contributors/time-based/team-members',
                            'id': str(self.team_member.pk),
                        }
                    }
                },
            }}),
            user=user
        )
        self.team_member.refresh_from_db()

    def assertNotAvailable(self):
        self.assertIn('Transition is not available', self.response.content.decode())

    def test_reapply(self):
        self.team.participant_limit = 2
        self.team.save()

        self.transition(self.team_member.user, 'reapply')
        self.assertStatus(201)
        self.assertEqual(self.team_member.status, 'active')

    def test_reapply_to_full_team(self):
        self.team.participant_limit = 1
        self.team.save()

        self.transition(self.team_member.user, 'reapply')
        self.assertStatus(400)
        self.assertNotAvailable()
        self.assertEqual(self.team_member.status, 'withdrawn')

    def test_reapply_to_team_with_full_status(self):
        Team.objects.filter(pk=self.team.pk).update(status='full')

        self.transition(self.team_member.user, 'reapply')
        self.assertStatus(400)
        self.assertNotAvailable()

    def test_captain_readds_member_to_full_team(self):
        self.team_member.states.reapply(save=True)
        self.team_member.states.remove(save=True)
        self.team.participant_limit = 1
        self.team.save()

        self.transition(self.captain, 'readd')
        self.assertStatus(400)
        self.assertNotAvailable()
        self.assertEqual(self.team_member.status, 'removed')

    def test_captain_readds_member_to_team_with_place_left(self):
        self.team_member.states.reapply(save=True)
        self.team_member.states.remove(save=True)
        self.team.participant_limit = 2
        self.team.save()

        self.transition(self.captain, 'readd')
        self.assertStatus(201)
        self.assertEqual(self.team_member.status, 'active')

    def test_staff_readds_member_to_full_team(self):
        self.team_member.states.reapply(save=True)
        self.team_member.states.remove(save=True)
        self.team.participant_limit = 1
        self.team.save()

        self.transition(BlueBottleUserFactory.create(is_staff=True), 'readd')
        self.assertStatus(400)
        self.assertNotAvailable()
        self.assertEqual(self.team_member.status, 'removed')

    def test_other_user_reapplies_to_full_team(self):
        self.team.participant_limit = 1
        self.team.save()

        self.transition(BlueBottleUserFactory.create(), 'reapply')
        self.assertStatus(400)
        self.assertIn('Transition is not available', self.response.content.decode())
        self.assertEqual(self.team_member.status, 'withdrawn')
