import io
import json
from datetime import timedelta, date
from unittest import mock

from django.core import mail
from django.urls import reverse
from openpyxl import load_workbook
from rest_framework import status

from bluebottle.activities.tests.factories import TextQuestionFactory, \
    TextAnswerFactory, RemoteMemberFactory
from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.tests.factories import GoodDeedFactory, PersonFactory
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.deeds.serializers import (
    DeedSerializer, DeedTransitionSerializer,
    DeedParticipantSerializer, DeedParticipantTransitionSerializer
)
from bluebottle.deeds.tests.factories import DeedFactory, DeedParticipantFactory
from bluebottle.files.tests.factories import ImageFactory
from bluebottle.initiatives.models import InitiativePlatformSettings
from bluebottle.initiatives.tests.factories import InitiativeFactory
from bluebottle.members.models import MemberPlatformSettings
from bluebottle.scim.models import SCIMPlatformSettings
from bluebottle.segments.tests.factories import SegmentFactory
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.organizations import OrganizationFactory, OrganizationMemberFactory
from bluebottle.test.factory_models.projects import ThemeFactory
from bluebottle.test.utils import APITestCase


class DeedsListViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        self.url = reverse('deed-list')
        self.serializer = DeedSerializer
        self.factory = DeedFactory

        self.defaults = {
            'initiative': InitiativeFactory.create(status='approved', owner=self.user),
            'start': date.today() + timedelta(days=10),
            'end': date.today() + timedelta(days=20),
            'theme': ThemeFactory.create()
        }

        self.fields = ['initiative', 'start', 'end', 'title', 'description', 'theme']

        settings = InitiativePlatformSettings.load()
        settings.activity_types.append('deed')
        settings.save()

    def test_get_not_allowed(self):
        self.perform_get()
        self.assertStatus(status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_create_complete(self):
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_201_CREATED)

        self.assertIncluded('initiative')
        self.assertIncluded('owner')

        self.assertAttribute('start')
        self.assertAttribute('end')

        self.assertPermission('PUT', True)
        self.assertPermission('GET', True)
        self.assertPermission('PATCH', True)

        self.assertTransition('publish')
        self.assertTransition('delete')

    def test_create_member_organization(self):
        membership = OrganizationMemberFactory.create(member=self.user)
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertEqual(self.model.organization, membership.organization)
        self.assertRelationship('partner-organization', [membership.organization])

    def test_create_member_organization_can_be_changed(self):
        OrganizationMemberFactory.create(member=self.user)
        other = OrganizationFactory.create()
        self.defaults['partner_organization'] = other
        self.fields.append('partner_organization')
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertEqual(self.model.organization, other)

    def test_create_member_organization_precedes_initiative(self):
        membership = OrganizationMemberFactory.create(member=self.user)
        initiative = self.defaults['initiative']
        initiative.has_organization = True
        initiative.organization = OrganizationFactory.create()
        initiative.save()
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertEqual(self.model.organization, membership.organization)

    def test_create_without_membership_picks_organization(self):
        other = OrganizationFactory.create()
        self.defaults['partner_organization'] = other
        self.fields.append('partner_organization')
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertEqual(self.model.organization, other)

    def test_create_without_membership_no_organization(self):
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertIsNone(self.model.organization)

    def test_custom_question_not_required(self):
        TextQuestionFactory.create(
            required=False
        )
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertTransition('publish')

    def test_custom_question_required(self):
        TextQuestionFactory.create(
            required=True
        )
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertNotTransition('publish')

    def test_create_incomplete(self):
        self.defaults['description'] = ''
        self.perform_create(user=self.user)

        self.assertStatus(status.HTTP_201_CREATED)
        self.assertRequired('description')

    def test_create_error(self):
        self.defaults['start'] = self.defaults['end'] + timedelta(days=2)
        self.perform_create(user=self.user)

        self.assertStatus(status.HTTP_201_CREATED)
        self.assertHasError('end', 'The end date should be after the start date')

    def test_create_other_user(self):
        self.perform_create(user=BlueBottleUserFactory.create())
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_create_other_user_is_open(self):
        self.defaults['initiative'].is_open = True
        self.defaults['initiative'].save()

        self.perform_create(user=BlueBottleUserFactory.create())
        self.assertStatus(status.HTTP_201_CREATED)

    def test_create_other_user_is_open_not_approved(self):
        self.defaults['initiative'].is_open = True
        self.defaults['initiative'].states.cancel(save=True)

        self.perform_create(user=BlueBottleUserFactory.create())
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_create_anonymous(self):
        self.perform_create()

        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_create_disabled_activity_type(self):
        settings = InitiativePlatformSettings.load()
        settings.activity_types.remove('deed')
        settings.save()

        self.perform_create(user=self.user)

        self.assertStatus(status.HTTP_403_FORBIDDEN)


class DeedsDetailViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        self.serializer = DeedSerializer
        self.factory = DeedFactory

        owner = BlueBottleUserFactory.create(
            avatar=ImageFactory.create()
        )

        self.defaults = {
            'initiative': InitiativeFactory.create(status='approved', owner=owner),
            'description': json.dumps({'html': 'Some descrpition', 'delta': ''}),
            'start': date.today() + timedelta(days=10),
            'end': date.today() + timedelta(days=20),
            'owner': owner
        }
        self.model = self.factory.create(**self.defaults)

        self.accepted_participants = DeedParticipantFactory.create_batch(
            4, activity=self.model, status='accepted'
        )
        self.withdrawn_participants = DeedParticipantFactory.create_batch(
            4, activity=self.model, status='withdrawn'
        )

        self.url = reverse('deed-detail', args=(self.model.pk,))

        self.fields = ['initiative', 'start', 'end', 'title', 'description']

    def test_get_owner_organization(self):
        organization = OrganizationFactory.create(name='Owner org')
        OrganizationMemberFactory.create(member=self.model.owner, organization=organization)

        self.perform_get(user=self.model.owner)

        included = self.response.json()['included']
        owner = next(
            item for item in included
            if item['type'] == 'members' and item['id'] == str(self.model.owner.pk)
        )
        self.assertEqual(
            owner['relationships']['organization']['data']['id'], str(organization.pk)
        )
        self.assertIn(
            ('organizations', 'Owner org'),
            [(item['type'], item['attributes']['name']) for item in included
             if item['type'] == 'organizations']
        )

    def test_get_partner_organization_logo(self):
        organization = OrganizationFactory.create(logo=ImageFactory.create())
        self.model.partner_organization = organization
        self.model.save()

        self.perform_get(user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.assertIncluded('partner-organization.logo', organization.logo)

    def test_owner_can_publish_after_initiative_approved(self):
        initiative = InitiativeFactory.create(status='submitted', owner=self.model.owner)
        self.model.initiative = initiative
        self.model.save()

        initiative.states.approve(save=True)

        self.perform_get(user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.model.refresh_from_db()
        self.assertEqual(self.model.status, 'draft')
        self.assertTransition('publish')

    def test_get(self):
        self.perform_get(user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)

        self.assertIncluded('initiative')
        self.assertIncluded('owner')
        self.assertIncluded('owner.avatar')

        self.assertAttribute('start')
        self.assertAttribute('end')

        self.assertPermission('PUT', True)
        self.assertPermission('GET', True)
        self.assertPermission('PATCH', True)

        self.assertTransition('publish')
        self.assertTransition('delete')
        self.assertEqual(
            self.response.json()['data']['relationships']['contributors']['links']['active']['meta']['count'],
            len(self.accepted_participants)
        )

        contributors = self.loadLinkedRelated('contributors')
        self.assertObjectList(
            contributors,
            (self.accepted_participants + self.withdrawn_participants).reverse()
        )
        self.assertTrue(
            self.response.json()['data']['relationships']['updates']['links']['related'].endswith(
                reverse('activity-update-list', args=(self.model.pk,))
            ),
        )

    def test_get_with_answer(self):

        question = TextQuestionFactory.create(
            required=False,
            visibility='all',
        )
        answer = TextAnswerFactory.create(
            question=question,
            activity=self.model,
        )
        self.perform_get()
        self.assertStatus(status.HTTP_200_OK)
        self.assertRelationship('answers', [answer])

    def test_get_with_answer_hidden(self):

        question = TextQuestionFactory.create(
            required=False,
            visibility='managers',
        )
        TextAnswerFactory.create(
            question=question,
            activity=self.model,
        )
        self.perform_get()
        self.assertStatus(status.HTTP_200_OK)
        self.assertRelationship('answers', [])

    def test_get_with_answer_manager(self):

        question = TextQuestionFactory.create(
            required=False,
            visibility='managers',
        )
        answer = TextAnswerFactory.create(
            question=question,
            activity=self.model,
        )
        self.perform_get(self.model.owner)
        self.assertStatus(status.HTTP_200_OK)
        self.assertRelationship('answers', [answer])

    def test_get_with_segments(self):
        segment = SegmentFactory.create(
            name="SDG1"
        )
        self.model.segments.add(segment)
        self.model.save()
        self.perform_get(user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)

        self.assertRelationship('segments', [segment])

    def test_get_closed_segment(self):
        segment = SegmentFactory.create(
            name="SDG1",
            closed=True
        )
        self.model.segments.add(segment)
        self.model.save()
        self.perform_get()

        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_get_closed_segment_logged_in(self):
        segment = SegmentFactory.create(
            name="SDG1",
            closed=True
        )
        self.model.segments.add(segment)
        self.model.save()
        self.perform_get(user=BlueBottleUserFactory.create())

        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_get_closed_segment_logged_in_with_segment(self):
        segment = SegmentFactory.create(
            name="SDG1",
            closed=True
        )

        SegmentFactory.create(
            name="SDG2",
            closed=True
        )

        self.model.segments.add(segment)
        self.model.save()
        user = BlueBottleUserFactory.create()
        user.segments.add(segment)
        user.save()
        self.perform_get(user=user)

        self.assertStatus(status.HTTP_200_OK)

    def test_get_calendar_links(self):
        self.perform_get(user=self.model.owner)

        links = self.response.json()['data']['attributes']['links']

        self.assertTrue(
            links['ical'].startswith(
                reverse('deed-ical', args=(self.model.pk,))
            )
        )

        response = self.client.get(links['ical'])
        self.assertTrue(response.status_code, 200)

    def test_get_with_participant(self):
        participant = DeedParticipantFactory.create(
            activity=self.model,
            status='withdrawn',
            user=self.user
        )
        self.perform_get(user=self.user)

        self.assertStatus(status.HTTP_200_OK)

        self.assertIncluded('initiative')
        self.assertIncluded('owner')
        self.assertIncluded('my-contributor', participant)

        self.assertPermission('PUT', False)
        self.assertPermission('GET', True)
        self.assertPermission('PATCH', False)
        self.assertEqual(
            self.response.json()['data']['relationships']['contributors']['links']['active']['meta']['count'],
            len(self.accepted_participants)
        )
        contributors = self.loadLinkedRelated('contributors')
        self.assertObjectList(
            contributors,
            (self.accepted_participants + [participant]).reverse()
        )

    def test_get_with_participant_team(self):
        self.model.team_activity = 'teams'
        self.model.save()

        participant = DeedParticipantFactory.create(
            activity=self.model,
            user=self.user
        )
        self.perform_get(user=self.user)

        self.assertStatus(status.HTTP_200_OK)

        self.assertIncluded('my-contributor', participant)

    def test_get_anonymous(self):
        self.perform_get()

        self.assertStatus(status.HTTP_200_OK)

        self.assertIncluded('initiative')
        self.assertIncluded('owner')

        self.assertPermission('PUT', False)
        self.assertPermission('GET', True)
        self.assertPermission('PATCH', False)
        self.assertEqual(
            self.response.json()['data']['relationships']['contributors']['links']['active']['meta']['count'],
            len(self.accepted_participants)
        )
        contributors = self.loadLinkedRelated('contributors')
        self.assertObjectList(
            contributors,
            self.accepted_participants.reverse()
        )

    def test_get_closed_site(self):
        with self.closed_site():
            self.perform_get()

        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_put(self):
        new_description = 'Test description'
        self.perform_update({'description': new_description}, user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)

        self.assertAttribute('description', new_description)

    def test_put_member_organization_can_be_changed(self):
        membership = OrganizationMemberFactory.create(member=self.model.owner)
        self.model.organization = membership.organization
        self.model.save()
        other = OrganizationFactory.create()

        self.perform_update({'partner_organization': other}, user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.model.refresh_from_db()
        self.assertEqual(self.model.organization, other)

    def test_put_member_other_organization_stays_editable(self):
        OrganizationMemberFactory.create(member=self.model.owner)
        other = OrganizationFactory.create()

        self.perform_update({'partner_organization': other}, user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.model.refresh_from_db()
        self.assertEqual(self.model.organization, other)

    def test_put_without_membership_changes_organization(self):
        other = OrganizationFactory.create()

        self.perform_update({'partner_organization': other}, user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)
        self.model.refresh_from_db()
        self.assertEqual(self.model.organization, other)

    def test_put_synced_readonly(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()

        GoodDeedFactory.create(
            adopted=self.model
        )
        new_description = 'Test description'
        old_description = self.model.description.html

        self.perform_update({'description': new_description}, user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)

        self.assertAttribute('description', old_description)

    def test_put_start_after_end(self):
        self.model.status = 'open'
        self.model.save()

        self.perform_update(
            {'start': date.today() + timedelta(days=10), 'end': date.today() + timedelta(days=5)},
            user=self.model.owner
        )

        self.assertStatus(status.HTTP_400_BAD_REQUEST)

    def test_put_missing_description(self):
        self.perform_update(
            {
                'title': '',
                'description': '',
                'start': None,
                'end': None,
            },
            user=self.model.owner
        )
        self.assertStatus(status.HTTP_200_OK)

        self.model.refresh_from_db()
        self.assertAttribute('description', '')
        self.assertAttribute('title', '')
        self.assertAttribute('start', None)
        self.assertAttribute('end', None)

    def test_put_open_missing_description(self):
        self.model.status = 'open'
        self.model.save()

        self.perform_update(
            {
                'title': '',
                'description': '',
                'start': None,
                'end': None,
            },
            user=self.model.owner
        )

        self.assertStatus(status.HTTP_400_BAD_REQUEST)
        self.assertError('title')
        self.assertError('description')

    def test_put_initiative_owner(self):
        new_description = 'Test description'
        self.perform_update(
            {'description': new_description},
            user=self.model.initiative.owner
        )

        self.assertStatus(status.HTTP_200_OK)

        self.assertAttribute('description', new_description)

    def test_put_initiative_activity_manager(self):
        new_description = 'Test description'
        self.perform_update(
            {'description': new_description},
            user=self.model.initiative.activity_managers.first()
        )

        self.assertStatus(status.HTTP_200_OK)

        self.assertAttribute('description', new_description)

    def test_other_user(self):
        new_description = 'Test description'
        self.perform_update({'description': new_description}, user=self.user)

        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_no_user(self):
        new_description = 'Test description'
        self.perform_update({'description': new_description})

        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_meta_translations_in_response(self):
        member_settings = MemberPlatformSettings.load()
        member_settings.translate_user_content = True
        member_settings.save()
        mock_translation_response = {
            'value': 'In het Nederlands',
            'source_language': 'en'
        }

        with mock.patch(
            'bluebottle.translations.utils.get_translation_response',
            return_value=mock_translation_response
        ):
            response = self.client.get(self.url, HTTP_X_APPLICATION_LANGUAGE='nl')

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            data = json.loads(response.content)

            self.assertIn('meta', data['data'])

            self.assertIn('translations', data['data']['meta'])

            self.assertIn('description', data['data']['meta']['translations'])
            self.assertEqual(data['data']['meta']['translations']['description']['value'], 'In het Nederlands')
            self.assertEqual(data['data']['meta']['translations']['description']['source_language'], 'en')

    def test_meta_translations_in_response_exception(self):
        member_settings = MemberPlatformSettings.load()
        member_settings.translate_user_content = True
        member_settings.save()

        with mock.patch(
            'bluebottle.translations.utils.get_translation_response',
            side_effect=Exception('Something went wrong')
        ):
            response = self.client.get(self.url, HTTP_X_APPLICATION_LANGUAGE='nl')

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            data = json.loads(response.content)

        self.assertIn('meta', data['data'])

        self.assertIn('translations', data['data']['meta'])

        self.assertNotIn('description', data['data']['meta']['translations'])

    def test_meta_translations_advanced_mock(self):
        from bluebottle.test.factory_models.utils import LanguageFactory
        member_settings = MemberPlatformSettings.load()
        member_settings.translate_user_content = True
        member_settings.save()

        # Create Language objects for testing
        LanguageFactory.create(code='nl', language_name='Dutch', native_name='Nederlands')
        LanguageFactory.create(code='en', language_name='English', native_name='English')

        # Set explicit title and description
        self.model.title = 'This is my activity'
        self.model.description = json.dumps({"html": "We're going to change the world!", "delta": ""})
        self.model.save()

        # Mock function that reverses string for 'nl' language and uppercases for 'de' language
        def mock_translation_side_effect(text, target_language):
            if target_language == 'nl':
                # Reverse the string
                return {
                    'value': text[::-1],
                    'source_language': 'en'
                }
            elif target_language == 'en':
                # Uppercase the string
                return {
                    'value': text.upper(),
                    'source_language': 'bg'
                }
            return {
                'value': text,
                'source_language': 'bg'
            }

        with mock.patch(
            'bluebottle.translations.utils.get_translation_response',
            side_effect=mock_translation_side_effect
        ):
            # Test with 'nl' language - should reverse the strings
            response = self.client.get(self.url, HTTP_X_APPLICATION_LANGUAGE='nl')

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            data = json.loads(response.content)

            self.assertIn('meta', data['data'])
            self.assertIn('translations', data['data']['meta'])

            self.assertIn('description', data['data']['meta']['translations'])
            self.assertEqual(data['data']['meta']['translations']['description']['value'],
                             "!dlrow eht egnahc ot gniog er'eW")
            self.assertEqual(data['data']['meta']['translations']['description']['source_language'], 'en')

            # Test with 'de' language - should uppercase the strings
            response = self.client.get(self.url, HTTP_X_APPLICATION_LANGUAGE='en')

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            data = json.loads(response.content)

            self.assertIn('meta', data['data'])
            self.assertIn('translations', data['data']['meta'])

            self.assertIn('description', data['data']['meta']['translations'])
            self.assertEqual(data['data']['meta']['translations']['description']['value'],
                             "WE'RE GOING TO CHANGE THE WORLD!")
            self.assertEqual(data['data']['meta']['translations']['description']['source_language'], 'bg')

    def test_get_remote_contributor_count(self):
        for _ in range(2):
            DeedParticipantFactory.create(
                activity=self.model, status='accepted', user=None,
                remote_user=RemoteMemberFactory.create()
            )
        for contributor_status in ('new', 'failed'):
            DeedParticipantFactory.create(
                activity=self.model, status=contributor_status, user=None,
                remote_user=RemoteMemberFactory.create()
            )

        self.perform_get(user=self.model.owner)
        self.assertStatus(status.HTTP_200_OK)
        self.assertMeta('remote-contributor-count', 2)

    def test_get_remote_contributor_count_no_remote_users(self):
        self.perform_get(user=self.model.owner)
        self.assertStatus(status.HTTP_200_OK)
        self.assertMeta('remote-contributor-count', 0)


class DeedTransitionListViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        self.url = reverse('deed-transition-list')
        self.serializer = DeedTransitionSerializer

        self.activity = DeedFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            start=date.today() + timedelta(days=10),
            end=date.today() + timedelta(days=20),
        )

        self.defaults = {
            'resource': self.activity,
            'transition': 'publish',
        }

        self.fields = ['resource', 'transition', ]

    def test_publish(self):
        self.perform_create(user=self.activity.owner)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertIncluded('resource', self.activity)

        self.activity.refresh_from_db()
        self.assertEqual(self.defaults['resource'].status, 'open')

    def test_submit_other_user(self):
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        self.activity.refresh_from_db()
        self.assertEqual(self.defaults['resource'].status, 'draft')

    def test_submit_no_user(self):
        self.perform_create()
        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        self.activity.refresh_from_db()
        self.assertEqual(self.defaults['resource'].status, 'draft')


class RelatedDeedParticipantViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        self.serializer = DeedParticipantSerializer
        self.factory = DeedParticipantFactory

        self.activity = DeedFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            start=date.today() + timedelta(days=10),
            end=date.today() + timedelta(days=20),
        )

        DeedParticipantFactory.create_batch(5, activity=self.activity, status='accepted')
        DeedParticipantFactory.create_batch(5, activity=self.activity, status='withdrawn')

        self.url = reverse('related-deed-participants', args=(self.activity.pk,))

    def test_get(self):
        self.perform_get(user=self.activity.owner)
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(10)

        self.assertTrue(
            all(
                participant['attributes']['status'] in ('accepted', 'withdrawn')
                for participant in self.response.json()['data']
            )
        )

        included_users = self.get_included('user')
        meta = self.response.json()['meta']
        self.assertEqual(meta['pagination']['count'], 10)
        self.assertEqual(len(included_users), 8)
        for member in included_users:
            self.assertIsNotNone(member['attributes']['last-name'])

    def test_get_remote_participant(self):
        self.activity.contributors.all().delete()
        for i in range(5):
            actor = PersonFactory.create()
            remote_user = adapter.adopt(actor)
            adapter.adopt(actor.source)
            DeedParticipantFactory.create(
                activity=self.activity, status='accepted', user=None, remote_user=remote_user
            )

        self.perform_get(user=self.activity.owner)
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)

        self.assertTrue(
            all(
                participant['attributes']['status'] in ('accepted', 'withdrawn')
                for participant in self.response.json()['data']
            )
        )

        for member in self.get_included('remote-user'):
            self.assertIsNotNone(member['attributes']['last-name'])
            self.assertIsNotNone(member['relationships']['source'])

            organization = self.get_included('source', [member])[0]
            self.assertTrue(organization['attributes']['name'])

    def test_get_staff(self):
        self.perform_get(user=BlueBottleUserFactory.create(is_staff=True))
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(10)

        self.assertTrue(
            all(
                participant['attributes']['status'] in ('accepted', 'withdrawn')
                for participant in self.response.json()['data']
            )
        )

        for member in self.get_included('user'):
            self.assertIsNotNone(member['attributes']['last-name'])

    def test_get_hide_first_name(self):
        MemberPlatformSettings.objects.update_or_create(display_member_names='first_name')

        self.perform_get(user=self.activity.owner)
        self.assertStatus(status.HTTP_200_OK)

        for member in self.get_included('user'):
            self.assertIsNotNone(member['attributes']['last-name'])

    def test_get_user(self):
        self.perform_get(user=self.user)
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)

        self.assertTrue(
            all(
                participant['attributes']['status'] == 'accepted'
                for participant in self.response.json()['data']
            )
        )

    def test_get_user_hide_first_name(self):
        DeedParticipantFactory.create(
            activity=self.activity, status='accepted', user=self.activity.owner
        )
        MemberPlatformSettings.objects.update_or_create(display_member_names='first_name')

        self.perform_get(user=self.user)
        self.assertStatus(status.HTTP_200_OK)

        for member in self.get_included('user'):
            if member['id'] == str(self.activity.owner.pk):
                self.assertIsNotNone(member['attributes']['last-name'])
                self.assertEqual(member['attributes']['full-name'], self.activity.owner.full_name)
            else:
                self.assertIsNone(member['attributes']['last-name'])
                self.assertEqual(member['attributes']['full-name'], member['attributes']['first-name'])

    def test_get_user_succeeded(self):
        self.activity.start = date.today() - timedelta(days=10)
        self.activity.end = date.today() - timedelta(days=5)
        self.activity.save()

        self.perform_get(user=self.user)
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)

        self.assertTrue(
            all(
                participant['attributes']['status'] == 'succeeded'
                for participant in self.response.json()['data']
            )
        )

    def test_get_anonymous(self):
        self.perform_get()
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)

        self.assertTrue(
            all(
                participant['attributes']['status'] == 'accepted'
                for participant in self.response.json()['data']
            )
        )

    def test_get_anonymous_hide_first_name(self):
        MemberPlatformSettings.objects.update_or_create(display_member_names='first_name')

        self.perform_get()
        self.assertStatus(status.HTTP_200_OK)

        for member in self.get_included('user'):
            self.assertIsNone(member['attributes']['last-name'])

    def test_get_closed_site(self):
        with self.closed_site():
            self.perform_get()
            self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def create_remote_contributors(self):
        return [
            DeedParticipantFactory.create(
                activity=self.activity,
                status='accepted',
                user=None,
                remote_user=RemoteMemberFactory.create()
            )
            for _ in range(2)
        ]

    def assertRemoteContributors(self, remote_contributors, included):
        ids = [item['id'] for item in self.response.json()['data']]
        for contributor in remote_contributors:
            self.assertEqual(str(contributor.pk) in ids, included)

    def test_get_user_remote_user(self):
        remote_contributors = self.create_remote_contributors()
        self.perform_get(user=self.user, query={'page[size]': 20})
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)
        self.assertRemoteContributors(remote_contributors, False)

    def test_get_anonymous_remote_user(self):
        remote_contributors = self.create_remote_contributors()
        self.perform_get(query={'page[size]': 20})
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)
        self.assertRemoteContributors(remote_contributors, False)

    def test_get_owner_remote_user(self):
        remote_contributors = self.create_remote_contributors()
        self.perform_get(user=self.activity.owner, query={'page[size]': 20})
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(12)
        self.assertRemoteContributors(remote_contributors, True)

    def test_get_activity_manager_remote_user(self):
        remote_contributors = self.create_remote_contributors()
        manager = BlueBottleUserFactory.create()
        self.activity.initiative.activity_manager = manager
        self.activity.initiative.save()

        self.perform_get(user=manager, query={'page[size]': 20})
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(12)
        self.assertRemoteContributors(remote_contributors, True)

    def test_get_staff_remote_user(self):
        remote_contributors = self.create_remote_contributors()
        self.perform_get(user=BlueBottleUserFactory.create(is_staff=True), query={'page[size]': 20})
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(12)
        self.assertRemoteContributors(remote_contributors, True)


class DeedParticipantListViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        self.url = reverse('deed-participant-list')
        self.serializer = DeedParticipantSerializer
        self.factory = DeedParticipantFactory

        self.activity = DeedFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            start=date.today() + timedelta(days=10),
            end=date.today() + timedelta(days=20),
        )

        self.defaults = {
            'activity': self.activity
        }

        self.fields = ['activity']

    def test_create(self):
        mail.outbox = []
        self.perform_create(user=self.user)

        self.assertStatus(status.HTTP_201_CREATED)

        self.assertIncluded('activity')
        self.assertIncluded('user')

        self.assertPermission('PUT', True)
        self.assertPermission('GET', True)
        self.assertPermission('PATCH', True)

        self.assertTransition('withdraw')
        self.assertEqual(len(mail.outbox), 2)

    def test_create_required_question(self):
        MemberPlatformSettings.objects.update_or_create(
            required_questions_location='contribution', require_birthdate=True
        )
        self.perform_create(user=self.user)

        self.assertStatus(status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.response.json()['errors'][0]['code'], 'required')

    def test_create_anonymous(self):
        self.perform_create()

        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_list_closed_anonymous(self):
        self.factory.create(**self.defaults)
        MemberPlatformSettings.objects.update(closed=True)

        self.perform_get()
        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_list_closed_user(self):
        self.factory.create(**self.defaults)
        MemberPlatformSettings.objects.update(closed=True)

        self.perform_get(user=self.user)
        self.assertStatus(status.HTTP_200_OK)

    def test_create_by_email_staff(self):
        mail.outbox = []
        staff = BlueBottleUserFactory.create(is_staff=True)
        data = self.data
        data['data']['attributes'] = {
            'email': self.user.email,
            'send_messages': True
        }
        self.perform_create(user=staff, data=data)

        self.assertStatus(status.HTTP_201_CREATED)

        self.assertIncluded('activity')
        self.assertIncluded('user')
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(self.activity.participants.count(), 1)

    def test_create_by_email_staff_no_messages(self):
        mail.outbox = []
        staff = BlueBottleUserFactory.create(is_staff=True)
        data = self.data
        data['data']['attributes'] = {
            'email': self.user.email,
            'send_messages': False
        }
        self.perform_create(user=staff, data=data)

        self.assertStatus(status.HTTP_201_CREATED)

        self.assertIncluded('activity')
        self.assertIncluded('user')
        self.assertEqual(len(mail.outbox), 0)

    def test_create_by_email_owner(self):
        """Deed owner can add a participant by email without having staff rights."""
        mail.outbox = []
        # activity.owner is not staff (from DeedFactory default)
        data = self.data
        data['data']['attributes'] = {
            'email': self.user.email,
            'send_messages': True
        }
        self.perform_create(user=self.activity.owner, data=data)

        self.assertStatus(status.HTTP_201_CREATED)
        self.assertIncluded('activity')
        self.assertIncluded('user')
        self.assertEqual(self.activity.participants.count(), 1)

    def test_create_by_email_new_user(self):
        staff = BlueBottleUserFactory.create(is_staff=True)

        data = self.data
        data['data']['attributes'] = {
            'email': 'new@example.com',
            'send_messages': False
        }
        self.perform_create(user=staff, data=data)

        self.assertStatus(status.HTTP_400_BAD_REQUEST)

    def test_create_by_email_new_user_closed(self):
        staff = BlueBottleUserFactory.create(is_staff=True)
        MemberPlatformSettings.objects.update_or_create(closed=True)

        data = self.data
        data['data']['attributes'] = {
            'email': 'new@example.com',
            'send_messages': False
        }
        self.perform_create(user=staff, data=data)
        self.assertEqual(self.activity.participants.count(), 1)

        self.assertStatus(status.HTTP_201_CREATED)

    def test_create_by_email_new_user_closed_scim_enabled(self):
        staff = BlueBottleUserFactory.create(is_staff=True)
        MemberPlatformSettings.objects.update_or_create(closed=True)
        SCIMPlatformSettings.objects.update_or_create(enabled=True)

        data = self.data
        data['data']['attributes'] = {
            'email': 'new@example.com',
            'send_messages': False
        }
        self.perform_create(user=staff, data=data)

        self.assertStatus(status.HTTP_400_BAD_REQUEST)

    def test_create_by_email_new_user_confirm_signup(self):
        staff = BlueBottleUserFactory.create(is_staff=True)

        MemberPlatformSettings.objects.update_or_create(closed=True)

        data = self.data
        data['data']['attributes'] = {
            'email': 'new@example.com',
            'send_messages': False
        }
        self.perform_create(user=staff, data=data)
        self.assertEqual(self.activity.participants.count(), 1)

        self.assertStatus(status.HTTP_201_CREATED)


class DeedParticipantTransitionListViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        self.url = reverse('deed-participant-transition-list')
        self.serializer = DeedParticipantTransitionSerializer

        self.participant = DeedParticipantFactory.create(
            activity=DeedFactory.create(
                initiative=InitiativeFactory.create(status='approved'),
                start=date.today() + timedelta(days=10),
                end=date.today() + timedelta(days=20),
            )
        )

        self.defaults = {
            'resource': self.participant,
            'transition': 'withdraw',
        }

        self.fields = ['resource', 'transition', ]

    def test_create(self):
        self.perform_create(user=self.participant.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertIncluded('resource', self.participant)

        self.participant.refresh_from_db()
        self.assertEqual(self.participant.status, 'withdrawn')

    def test_create_other_user(self):
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        self.participant.refresh_from_db()
        self.assertEqual(self.participant.status, 'accepted')

    def test_create_no_user(self):
        self.perform_create()
        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        self.participant.refresh_from_db()
        self.assertEqual(self.participant.status, 'accepted')


class ParticipantExportViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        initiative_settings = InitiativePlatformSettings.load()
        initiative_settings.enable_participant_exports = True
        initiative_settings.save()

        self.activity = DeedFactory.create(
            start=date.today() + timedelta(days=10),
            end=date.today() + timedelta(days=20),
        )

        self.participants = DeedParticipantFactory.create_batch(
            5, activity=self.activity
        )
        self.url = reverse('deed-detail', args=(self.activity.pk,))

    @property
    def export_url(self):
        if self.response and self.response.json()['data']['attributes']['participants-export-url']:
            return self.response.json()['data']['attributes']['participants-export-url']['url']

    def test_get_owner(self):
        self.perform_get(user=self.activity.owner)
        self.assertStatus(status.HTTP_200_OK)
        response = self.client.get(self.export_url)

        sheet = load_workbook(filename=io.BytesIO(response.content)).get_active_sheet()
        rows = list(sheet.values)
        self.assertEqual(
            rows[0], ('Email', 'Name', 'Registration Date', 'Status')
        )

    def test_get_owner_incorrect_hash(self):
        self.perform_get(user=self.activity.owner)
        self.assertStatus(status.HTTP_200_OK)
        response = self.client.get(self.export_url + 'test')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_get_participant(self):
        self.perform_get(user=self.participants[0].user)
        self.assertIsNone(self.export_url)

    def test_get_other_user(self):
        self.perform_get(user=self.user)
        self.assertIsNone(self.export_url)

    def test_get_no_user(self):
        self.perform_get()
        self.assertIsNone(self.export_url)


class DeedParticipantDetailViewAPITestCase(APITestCase):
    serializer = DeedParticipantSerializer

    def setUp(self):
        super().setUp()

        self.activity = DeedFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            start=date.today() + timedelta(days=10),
            end=date.today() + timedelta(days=20),
        )
        self.participant = DeedParticipantFactory.create(activity=self.activity)
        self.url = reverse('deed-participant-detail', args=(self.participant.pk,))

    def test_get_user(self):
        self.perform_get(user=self.participant.user)

        self.assertStatus(status.HTTP_200_OK)

        self.assertIncluded('activity', self.activity)
        self.assertIncluded('user', self.participant.user)

    def test_get_other_user(self):
        self.perform_get(user=BlueBottleUserFactory.create())

        self.assertStatus(status.HTTP_200_OK)

        self.assertIncluded('activity', self.activity)
        self.assertIncluded('user', self.participant.user)

    def test_get_anonymous(self):
        self.perform_get()

        self.assertStatus(status.HTTP_200_OK)

        self.assertIncluded('activity', self.activity)
        self.assertIncluded('user', self.participant.user)

    def test_get_anonymous_closed_site(self):
        with self.closed_site():
            self.perform_get()

        self.assertStatus(status.HTTP_401_UNAUTHORIZED)
