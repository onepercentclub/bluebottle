
from future import standard_library
standard_library.install_aliases()
from urllib.parse import urlencode
import datetime
import json
import os
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.test import tag
from django.test.utils import override_settings
from django.urls import reverse
from django.utils.timezone import now
from django_elasticsearch_dsl.test import ESTestCase
from moneyed import Money
from rest_framework import status
from sorl.thumbnail.shortcuts import get_thumbnail

from bluebottle.collect.tests.factories import CollectActivityFactory, CollectContributorFactory
from bluebottle.deeds.tests.factories import DeedFactory, DeedParticipantFactory
from bluebottle.files.tests.factories import ImageFactory
from bluebottle.funding.tests.factories import DonorFactory, FundingFactory
from bluebottle.initiatives.tests.factories import InitiativeFactory
from bluebottle.members.models import Member, MemberPlatformSettings
from bluebottle.scim.models import SCIMPlatformSettings
from bluebottle.organizations.models import Organization, OrganizationMember
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.organizations import (
    OrganizationContactFactory, OrganizationFactory, OrganizationMemberFactory
)
from bluebottle.test.factory_models.projects import ThemeFactory
from bluebottle.test.utils import BluebottleTestCase, JSONAPITestClient, get_first_included_by_type
from bluebottle.time_based.models import Registration, TimeContribution
from bluebottle.time_based.tests.factories import (
    DateActivityFactory,
    DateActivitySlotFactory,
    DateParticipantFactory,
    DateRegistrationFactory,
    DeadlineActivityFactory,
    DeadlineParticipantFactory,
    DeadlineRegistrationFactory,
    TimeContributionFactory,
)


class OrganizationsEndpointTestCase(BluebottleTestCase):
    """
    Base class for test cases for ``organizations`` module.

    The testing classes for ``organization`` module related to the API must
    subclass this.
    """

    def setUp(self):
        super(OrganizationsEndpointTestCase, self).setUp()
        self.client = JSONAPITestClient()

        self.user_1 = BlueBottleUserFactory.create()
        self.user_1_token = "JWT {0}".format(self.user_1.get_jwt_token())

        self.user_2 = BlueBottleUserFactory.create()

        self.organization_1 = OrganizationFactory.create(
            owner=self.user_1,
            name='Evil Knight'
        )
        self.organization_2 = OrganizationFactory.create(
            owner=self.user_1,
            name='Evel Knievel'
        )
        self.organization_3 = OrganizationFactory.create(
            owner=self.user_1,
            name='Hanson Kids'
        )
        self.organization_4 = OrganizationFactory.create(
            owner=self.user_1,
            name='Knight Rider'
        )
        self.organization_5 = OrganizationFactory.create(
            owner=self.user_2,
            name='Kids Club'
        )


class OrganizationListTestCase(OrganizationsEndpointTestCase):
    """
    Test case for ``OrganizationsList`` API view.
    """

    def test_unauth_api_organizations_list_endpoint(self):
        """
        Tests that the list of organizations can not be accessed if
        not authenticated.
        """
        response = self.client.get(reverse('organization_list'))

        self.assertEqual(response.status_code, 401)

    def test_auth_api_organizations_list_endpoint(self):
        """
        Tests that the list of organizations can be queried if authenticated
        but it will not return results unless a search term is supplied.
        """
        response = self.client.get(reverse('organization_list'),
                                   user=self.user_1)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['meta']['pagination']['count'], 5)

    def test_api_organizations_list_excludes_archived(self):
        self.organization_1.archived = True
        self.organization_1.save()

        response = self.client.get(reverse('organization_list'), user=self.user_1)

        self.assertEqual(response.data['meta']['pagination']['count'], 4)
        ids = [item['id'] for item in response.json()['data']]
        self.assertNotIn(str(self.organization_1.pk), ids)

    def test_api_organizations_search(self):
        """
        Tests that the organizations search is not intelligent.
        """
        # Search for organizations with "evil" in their name.
        url = "{}?{}".format(reverse('organization_list'), urlencode({'filter[search]': 'Evil'}))
        response = self.client.get(url, user=self.user_1)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Expect two organizations with 'ev'
        self.assertEqual(response.data['meta']['pagination']['count'], 1)

    def test_api_organizations_search_extended(self):
        """
        Tests that the list of organizations can be obtained from its
        endpoint with different order.
        """
        url = "{}?{}".format(reverse('organization_list'), urlencode({'filter[search]': 'Knight'}))
        response = self.client.get(url, user=self.user_1)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['meta']['pagination']['count'], 2)

    def test_api_organizations_search_case_insensitve(self):
        """
        Tests that the organizations search is case insensitive.
        """
        url = "{}?{}".format(reverse('organization_list'), urlencode({'filter[search]': 'kids'}))
        response = self.client.get(url, user=self.user_1)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['meta']['pagination']['count'], 2)


class OrganizationDetailTestCase(OrganizationsEndpointTestCase):
    """
    Test case for ``OrganizationsList`` API view.

    Endpoint: /api/organizations/{pk}
    """

    def test_anonymous_api_organizations_detail_endpoint(self):
        response = self.client.get(
            reverse('organization_detail', kwargs={'pk': self.organization_1.pk})
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()['data']['id'], str(self.organization_1.pk))
        stats = response.json()['data']['meta']['stats']
        self.assertEqual(stats['hours'], 0)
        self.assertEqual(stats['effort'], 0)
        self.assertEqual(stats['contributors'], 0)
        self.assertEqual(stats['amount'], {'amount': 0, 'currency': stats['amount']['currency']})
        self.assertEqual(stats['collected'], [])
        self.assertEqual(stats['impact'], [])

    def test_get_stats(self):
        initiative = InitiativeFactory.create(status='approved')

        deadline_activity = DeadlineActivityFactory.create(
            initiative=initiative,
            organization=self.organization_1,
            status='succeeded',
            start=datetime.date.today() - datetime.timedelta(weeks=2),
            deadline=datetime.date.today() - datetime.timedelta(weeks=1),
            registration_deadline=datetime.date.today() - datetime.timedelta(weeks=3)
        )
        DeadlineParticipantFactory.create_batch(3, activity=deadline_activity)

        date_activity = DateActivityFactory.create(
            initiative=initiative,
            organization=self.organization_1,
            status='succeeded',
            registration_deadline=datetime.date.today() - datetime.timedelta(weeks=2),
        )
        slot = DateActivitySlotFactory.create(
            activity=date_activity,
            start=now() - datetime.timedelta(weeks=1),
        )

        registrations = DateRegistrationFactory.create_batch(3, activity=date_activity)
        for registration in registrations:
            DateParticipantFactory.create(slot=slot, registration=registration)

        funding = FundingFactory.create(
            initiative=initiative,
            organization=self.organization_1,
            deadline=now() + datetime.timedelta(weeks=1),
            status='open'
        )
        for donor in DonorFactory.create_batch(3, activity=funding, user=None, amount=Money(10, 'USD')):
            donor.contributions.get().states.succeed(save=True)
        for donor in DonorFactory.create_batch(3, activity=funding, user=None, amount=Money(10, 'EUR')):
            donor.contributions.get().states.succeed(save=True)

        deed_activity = DeedFactory.create(
            initiative=initiative,
            organization=self.organization_1,
            status='open',
            start=datetime.date.today() - datetime.timedelta(days=10),
            end=datetime.date.today() + datetime.timedelta(days=5)
        )

        DeedParticipantFactory.create_batch(3, activity=deed_activity)
        participants = DeedParticipantFactory.create_batch(3, activity=deed_activity)
        for participant in participants:
            participant.states.withdraw(save=True)

        collect_activity = CollectActivityFactory.create(
            initiative=initiative,
            organization=self.organization_1,
            status='open',
            start=datetime.date.today() - datetime.timedelta(weeks=2),
        )
        collect_activity.realized = 100
        collect_activity.save()
        CollectContributorFactory.create_batch(3, activity=collect_activity)

        unrelated_activity = DeadlineActivityFactory.create(
            initiative=initiative,
            status='open',
            start=datetime.date.today() - datetime.timedelta(weeks=2),
            deadline=datetime.date.today() + datetime.timedelta(weeks=1),
            registration_deadline=datetime.date.today() - datetime.timedelta(weeks=3)
        )
        DeadlineParticipantFactory.create_batch(3, activity=unrelated_activity)

        response = self.client.get(
            reverse('organization_detail', kwargs={'pk': self.organization_1.pk})
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        stats = response.json()['data']['meta']['stats']
        self.assertEqual(stats['hours'], 18.0)
        self.assertEqual(stats['amount'], {'amount': 75.0, 'currency': 'EUR'})
        self.assertEqual(stats['contributors'], 18)
        self.assertEqual(stats['effort'], 3)

    def test_anonymous_cannot_update(self):
        data = {
            'data': {
                'type': 'organizations',
                'id': self.organization_1.pk,
                'attributes': {
                    'name': 'Hacked',
                    'slogan': 'nope',
                }
            }
        }
        response = self.client.put(
            reverse('organization_detail', kwargs={'pk': self.organization_1.pk}),
            json.dumps(data),
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_closed_platform_anonymous(self):
        MemberPlatformSettings.objects.update(closed=True)
        try:
            response = self.client.get(
                reverse('organization_detail', kwargs={'pk': self.organization_1.pk})
            )
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        finally:
            MemberPlatformSettings.objects.update(closed=False)

    def test_closed_platform_authenticated(self):
        MemberPlatformSettings.objects.update(closed=True)
        try:
            response = self.client.get(
                reverse('organization_detail', kwargs={'pk': self.organization_1.pk}),
                user=self.user_1,
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK)
        finally:
            MemberPlatformSettings.objects.update(closed=False)


class OrganizationDetailMembersTestCase(OrganizationsEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.colleague = OrganizationMemberFactory.create(
            organization=self.organization_1, role='manager'
        )
        self.member = OrganizationMemberFactory.create(organization=self.organization_1)
        self.url = reverse('organization_detail', kwargs={'pk': self.organization_1.pk})

    def get(self, user=None):
        return self.client.get(self.url, user=user)

    def assert_members_visible(self, response):
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(
            len(data['data']['relationships']['members']['data']), 2
        )
        included = {(i['type'], i['id']): i for i in data['included']}
        membership = included[('organization-members', str(self.colleague.pk))]
        self.assertEqual(membership['attributes']['role'], 'manager')
        self.assertIn(('members', str(self.colleague.member.pk)), included)

    def assert_members_hidden(self, response):
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertNotIn('members', data['data']['relationships'])
        self.assertNotIn(
            'organization-members', [i['type'] for i in data.get('included', [])]
        )

    def test_member(self):
        self.assert_members_visible(self.get(self.member.member))

    def test_staff(self):
        self.assert_members_visible(
            self.get(BlueBottleUserFactory.create(is_staff=True))
        )

    def test_superuser(self):
        self.assert_members_visible(
            self.get(BlueBottleUserFactory.create(is_superuser=True))
        )

    def test_anonymous(self):
        self.assert_members_hidden(self.get())

    def test_other_user(self):
        self.assert_members_hidden(self.get(self.user_2))

    def test_owner_without_membership(self):
        self.assert_members_hidden(self.get(self.user_1))

    def test_member_of_other_organization(self):
        other = OrganizationMemberFactory.create(organization=self.organization_2)
        self.assert_members_hidden(self.get(other.member))


class ManageOrganizationListTestCase(OrganizationsEndpointTestCase):
    """
    Test case for ``ManageOrganizationsList`` API view.

    Endpoint: /api/organizations
    """

    def setUp(self):
        super(ManageOrganizationListTestCase, self).setUp()

        self.post_data = {
            'data': {
                'type': 'organizations',
                'attributes': {
                    'name': '1%Club',
                    'slug': 'hm',
                    'slogan': 'some slogan',
                    'story': '<p>some story</p>',
                    'website': 'http://onepercentclub.com',
                }
            }
        }

    def test_api_manage_organizations_list_user_filter(self):
        """
        Tests that all organizations are returned if there is not a search term supplied.
        """
        response = self.client.get(reverse('organization_list'), user=self.user_1)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['meta']['pagination']['count'], 5)

    def test_api_manage_organizations_list_post(self):
        """
        Tests POSTing new data to the endpoint.
        """
        post_data = self.post_data

        response = self.client.post(
            reverse('organization_list'),
            json.dumps(post_data),
            user=self.user_1)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        org_id = response.data['id']

        # Check the data.
        organization = Organization.objects.get(pk=org_id)
        self.assertEqual(organization.name, '1%Club')
        self.assertEqual(organization.slug, '1club')
        self.assertEqual(organization.slogan, 'some slogan')
        self.assertIn('some story', organization.story.html)

    def test_api_manage_organizations_update_slogan(self):
        """
        Tests POSTing new data to the endpoint.
        """
        response = self.client.post(
            reverse('organization_list'),
            json.dumps(self.post_data),
            user=self.user_1)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Update slogan
        org_id = response.data['id']
        self.post_data['data']['id'] = org_id
        self.post_data['data']['attributes']['slogan'] = 'Bla bla'
        url = reverse('organization_detail', kwargs={'pk': org_id})

        response = self.client.put(
            url,
            json.dumps(self.post_data),
            user=self.user_1)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Check the data.
        organization = Organization.objects.get(pk=org_id)
        self.assertEqual(organization.slogan, 'Bla bla')

    def test_api_manage_organizations_update_other_user(self):
        """
        Tests POSTing new data to the endpoint.
        """
        response = self.client.post(
            reverse('organization_list'),
            json.dumps(self.post_data),
            user=self.user_1)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Update slogan
        org_id = response.data['id']
        self.post_data['data']['id'] = org_id
        self.post_data['data']['attributes']['slogan'] = 'Bla bla'
        url = reverse('organization_detail', kwargs={'pk': org_id})

        response = self.client.put(
            url,
            json.dumps(self.post_data),
            user=BlueBottleUserFactory.create())
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        response = self.client.patch(
            url,
            json.dumps(self.post_data),
            user=BlueBottleUserFactory.create())

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class ManageOrganizationContactTestCase(OrganizationsEndpointTestCase):
    """
    Test case for ``OrganizationContact`` API

    Endpoint: /api/organizations/contacts
    """

    def test_create_contact(self):
        data = {
            'data': {
                'type': 'organization-contacts',
                'attributes': {
                    'name': 'Brian Brown',
                    'email': 'brian@brown.com',
                    'phone': '555-1243'
                }
            }
        }

        response = self.client.post(
            reverse('organization_contact_list'),
            json.dumps(data),
            user=self.user_1
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['name'], 'Brian Brown')

    def test_create_contact_without_phone(self):
        data = {
            'data': {
                'type': 'organization-contacts',
                'attributes': {
                    'name': 'Brian Brown',
                    'email': 'brian@brown.com'
                }
            }
        }

        response = self.client.post(
            reverse('organization_contact_list'),
            json.dumps(data),
            user=self.user_1
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['name'], 'Brian Brown')

    def test_organization_contact(self):
        contact = OrganizationContactFactory.create(owner=self.user_1)

        response = self.client.get(
            reverse('organization_contact_detail', kwargs={'pk': contact.pk}),
            user=self.user_1
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], contact.name)


class ManageOrganizationDetailTestCase(OrganizationsEndpointTestCase):
    """
    Test case for ``OrganizationsList`` API view.

    Endpoint: /api/organizations/{pk}
    """

    def test_manage_organizations_detail_get_anonymous(self):
        """
        Public platforms allow anonymous GET of organization detail.
        """
        response = self.client.get(
            reverse('organization_detail',
                    kwargs={'pk': self.organization_1.pk}))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_manage_organizations_detail_get_success(self):
        """
        Tests a successful GET request over the endpoint.
        """
        response = self.client.get(reverse('organization_detail',
                                           kwargs={
                                               'pk': self.organization_1.pk}),
                                   user=self.user_1)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('stats', response.json()['data']['meta'])


class OrganizationManageTestCase(OrganizationsEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.manager = OrganizationMemberFactory.create(
            organization=self.organization_1, role='manager'
        )
        self.colleague = OrganizationMemberFactory.create(organization=self.organization_1)
        self.outsider = BlueBottleUserFactory.create()
        self.staff = BlueBottleUserFactory.create(is_staff=True)

        self.detail_url = reverse('organization_detail', kwargs={'pk': self.organization_1.pk})
        self.list_url = reverse('organization_member_list')

    def add(self, email, user=None, organization=None, role=None):
        organization = organization or self.organization_1
        attributes = {'email': email}
        if role:
            attributes['role'] = role
        data = {
            'data': {
                'type': 'organization-members',
                'attributes': attributes,
                'relationships': {
                    'organization': {
                        'data': {'type': 'organizations', 'id': organization.pk}
                    }
                },
            }
        }
        return self.client.post(self.list_url, json.dumps(data), user=user)

    def remove(self, membership, user=None):
        return self.client.delete(
            reverse('organization_member_detail', kwargs={'pk': membership.pk}), user=user
        )

    def change_role(self, membership, role, user=None):
        data = {
            'data': {
                'type': 'organization-members',
                'id': membership.pk,
                'attributes': {'role': role},
            }
        }
        return self.client.patch(
            reverse('organization_member_detail', kwargs={'pk': membership.pk}),
            json.dumps(data),
            user=user
        )

    def patch(self, user=None):
        data = {
            'data': {
                'type': 'organizations',
                'id': self.organization_1.pk,
                'attributes': {'name': 'New name', 'story': '<p>Our story</p>'},
            }
        }
        return self.client.patch(self.detail_url, json.dumps(data), user=user)

    def test_manager_can_update_organization(self):
        response = self.patch(self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.organization_1.refresh_from_db()
        self.assertEqual(self.organization_1.name, 'New name')

    def test_manager_has_patch_permission(self):
        response = self.client.get(self.detail_url, user=self.manager.member)
        self.assertTrue(response.json()['data']['meta']['permissions']['PATCH'])

    def test_member_can_update_organization(self):
        response = self.patch(self.colleague.member)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.organization_1.refresh_from_db()
        self.assertEqual(self.organization_1.name, 'New name')

    def test_member_has_patch_permission(self):
        response = self.client.get(self.detail_url, user=self.colleague.member)
        self.assertTrue(response.json()['data']['meta']['permissions']['PATCH'])

    def test_outsider_cannot_update_organization(self):
        response = self.patch(self.outsider)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def set_image(self, user=None, field='logo', owner=None):
        image = ImageFactory.create(owner=owner or user, file__from_path=TEST_IMAGE)
        data = {
            'data': {
                'type': 'organizations',
                'id': self.organization_1.pk,
                'relationships': {
                    field: {'data': {'type': 'images', 'id': str(image.pk)}}
                },
            }
        }
        return image, self.client.patch(self.detail_url, json.dumps(data), user=user)

    def test_manager_can_set_logo(self):
        image, response = self.set_image(self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.organization_1.refresh_from_db()
        self.assertEqual(self.organization_1.logo, image)
        self.assertEqual(
            response.json()['data']['relationships']['logo']['data']['id'], str(image.pk)
        )

    def test_member_can_set_logo(self):
        _, response = self.set_image(self.colleague.member)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

    def test_outsider_cannot_set_logo(self):
        _, response = self.set_image(self.outsider)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_anonymous_cannot_set_logo(self):
        _, response = self.set_image(owner=self.outsider)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_manager_can_set_image(self):
        image, response = self.set_image(self.manager.member, field='image')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.organization_1.refresh_from_db()
        self.assertEqual(self.organization_1.image, image)

    def test_add_existing_user(self):
        response = self.add(self.outsider.email, self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())
        membership = self.organization_1.members.get(member=self.outsider)
        self.assertEqual(membership.role, 'member')
        self.assertEqual(
            response.json()['data']['relationships']['member']['data']['id'],
            str(self.outsider.pk)
        )

    def test_add_email_is_case_insensitive(self):
        response = self.add(self.outsider.email.upper(), self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())

    def test_add_as_staff(self):
        response = self.add(self.outsider.email, self.staff)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())

    def test_add_new_email_on_closed_platform(self):
        MemberPlatformSettings.objects.update(closed=True)
        response = self.add('new.person@example.com', self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())
        membership = self.organization_1.members.get(member__email='new.person@example.com')
        self.assertFalse(membership.member.is_active)

    def test_add_unknown_email_on_open_platform(self):
        MemberPlatformSettings.objects.update(closed=False, confirm_signup=False)
        response = self.add('new.person@example.com', self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())
        self.assertTrue(response.json()['data']['attributes']['pending'])
        membership = self.organization_1.members.get(member__email='new.person@example.com')
        self.assertFalse(membership.member.is_active)

    def test_add_unknown_email_with_scim(self):
        SCIMPlatformSettings.objects.create(enabled=True)
        response = self.add('new.person@example.com', self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.json()['errors'][0]['detail'], 'User with email address not found'
        )
        self.assertFalse(Member.objects.filter(email='new.person@example.com').exists())

    def test_add_existing_member_is_not_pending(self):
        response = self.add(self.outsider.email, self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())
        self.assertFalse(response.json()['data']['attributes']['pending'])

    def test_pending_until_signed_up(self):
        self.add('new.person@example.com', self.manager.member)

        def pending():
            response = self.client.get(self.detail_url, user=self.manager.member)
            memberships = [
                item for item in response.json()['included']
                if item['type'] == 'organization-members'
            ]
            return {
                item['id']: item['attributes']['pending'] for item in memberships
            }

        membership = self.organization_1.members.get(member__email='new.person@example.com')
        self.assertTrue(pending()[str(membership.pk)])
        self.assertFalse(pending()[str(self.manager.pk)])

        Member.objects.filter(pk=membership.member.pk).update(is_active=True)
        self.assertFalse(pending()[str(membership.pk)])

    def test_add_invalid_email(self):
        MemberPlatformSettings.objects.update(closed=True)
        response = self.add('not-an-email', self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()['errors'][0]['detail'], 'Not a valid email address')

    def test_add_already_member(self):
        response = self.add(self.colleague.member.email, self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.json()['errors'][0]['detail'], 'Already a member of this organisation'
        )

    def test_add_member_of_other_organization(self):
        other = OrganizationMemberFactory.create(organization=self.organization_2)
        response = self.add(other.member.email, self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(self.organization_1.members.filter(member=other.member).exists())

    def test_add_as_member(self):
        response = self.add(self.outsider.email, self.colleague.member)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(self.organization_1.members.filter(member=self.outsider).exists())

    def test_add_new_email_as_member(self):
        MemberPlatformSettings.objects.update(closed=True)
        response = self.add('new.person@example.com', self.colleague.member)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(Member.objects.filter(email='new.person@example.com').exists())

    def test_add_as_outsider(self):
        response = self.add(self.outsider.email, BlueBottleUserFactory.create())
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_add_as_manager_of_other_organization(self):
        other = OrganizationMemberFactory.create(organization=self.organization_2, role='manager')
        response = self.add(self.outsider.email, other.member)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_add_anonymous(self):
        response = self.add(self.outsider.email)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_remove_member(self):
        response = self.remove(self.colleague, self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(self.organization_1.members.filter(pk=self.colleague.pk).exists())

    def test_remove_member_as_staff(self):
        response = self.remove(self.colleague, self.staff)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_remove_member_as_member(self):
        other = OrganizationMemberFactory.create(organization=self.organization_1)
        response = self.remove(other, self.colleague.member)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(self.organization_1.members.filter(pk=other.pk).exists())

    def test_remove_manager_as_member(self):
        response = self.remove(self.manager, self.colleague.member)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(self.organization_1.members.filter(pk=self.manager.pk).exists())

    def test_remove_manager_as_manager_of_other_organization(self):
        other = OrganizationMemberFactory.create(organization=self.organization_2, role='manager')
        response = self.remove(self.colleague, other.member)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_remove_member_as_outsider(self):
        response = self.remove(self.colleague, self.outsider)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(self.organization_1.members.filter(pk=self.colleague.pk).exists())

    def test_remove_member_anonymous(self):
        response = self.remove(self.colleague)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_remove_last_manager(self):
        response = self.remove(self.manager, self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(self.organization_1.members.filter(pk=self.manager.pk).exists())

    def test_remove_manager_when_another_manager_remains(self):
        OrganizationMemberFactory.create(organization=self.organization_1, role='manager')
        response = self.remove(self.manager, self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_add_manager(self):
        user = BlueBottleUserFactory.create()
        response = self.add(user.email, self.manager.member, role='manager')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())
        self.assertEqual(response.json()['data']['attributes']['role'], 'manager')
        self.assertEqual(
            self.organization_1.members.get(member=user).role, OrganizationMember.Roles.manager
        )

    def test_change_role_to_manager(self):
        response = self.change_role(self.colleague, 'manager', self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(response.json()['data']['attributes']['role'], 'manager')
        self.colleague.refresh_from_db()
        self.assertEqual(self.colleague.role, OrganizationMember.Roles.manager)

    def test_change_role_to_member(self):
        other = OrganizationMemberFactory.create(organization=self.organization_1, role='manager')
        response = self.change_role(other, 'member', self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        other.refresh_from_db()
        self.assertEqual(other.role, OrganizationMember.Roles.member)

    def test_change_own_role_when_another_manager_remains(self):
        OrganizationMemberFactory.create(organization=self.organization_1, role='manager')
        response = self.change_role(self.manager, 'member', self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())

    def test_change_role_of_last_manager(self):
        response = self.change_role(self.manager, 'member', self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.manager.refresh_from_db()
        self.assertEqual(self.manager.role, OrganizationMember.Roles.manager)

    def test_pending_manager_does_not_count_as_last_manager(self):
        self.add('new.person@example.com', self.manager.member, role='manager')

        response = self.change_role(self.manager, 'member', self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        response = self.remove(self.manager, self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_change_role_as_staff(self):
        response = self.change_role(self.colleague, 'manager', self.staff)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())

    def test_change_role_as_member(self):
        response = self.change_role(self.colleague, 'manager', self.colleague.member)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.colleague.refresh_from_db()
        self.assertEqual(self.colleague.role, OrganizationMember.Roles.member)

    def test_change_role_as_manager_of_other_organization(self):
        other = OrganizationMemberFactory.create(organization=self.organization_2, role='manager')
        response = self.change_role(self.colleague, 'manager', other.member)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_change_role_as_outsider(self):
        response = self.change_role(self.colleague, 'manager', self.outsider)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_change_role_anonymous(self):
        response = self.change_role(self.colleague, 'manager')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_change_role_invalid(self):
        response = self.change_role(self.colleague, 'owner', self.manager.member)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_change_role_does_not_move_member(self):
        data = {
            'data': {
                'type': 'organization-members',
                'id': self.colleague.pk,
                'attributes': {'role': 'manager'},
                'relationships': {
                    'member': {'data': {'type': 'members', 'id': self.outsider.pk}},
                },
            }
        }
        response = self.client.patch(
            reverse('organization_member_detail', kwargs={'pk': self.colleague.pk}),
            json.dumps(data),
            user=self.manager.member
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.colleague.refresh_from_db()
        self.assertNotEqual(self.colleague.member, self.outsider)


TEST_IMAGE = os.path.join(
    settings.PROJECT_ROOT, 'bluebottle', 'files', 'tests', 'files', 'test-image.png'
)


@override_settings(
    ELASTICSEARCH_DSL_AUTOSYNC=True,
    ELASTICSEARCH_DSL_AUTO_REFRESH=True
)
@tag('elasticsearch')
class OrganizationPreviewListAPITestCase(ESTestCase, BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.client = JSONAPITestClient()
        self.url = reverse('organization-preview-list')
        self.user = BlueBottleUserFactory.create()

    def search(self, search=None, sort=None, user=None, **params):
        if search is not None:
            params['filter[search]'] = search
        if sort:
            params['sort'] = sort

        if user is None:
            user = self.user

        self.response = self.client.get(self.url, params, user=user)
        self.assertEqual(self.response.status_code, status.HTTP_200_OK)
        self.data = json.loads(self.response.content)
        return self.data

    def assertFound(self, matching, count=None):
        self.assertEqual(
            self.data['meta']['pagination']['count'],
            len(matching) if count is None else count
        )
        self.assertEqual(
            set(item['id'] for item in self.data['data']),
            set(str(organization.pk) for organization in matching)
        )

    def get_result(self, organization):
        for item in self.data['data']:
            if item['id'] == str(organization.pk):
                return item
        self.fail(f'Organization {organization.pk} not found in results')

    # Permissions

    def test_anonymous(self):
        OrganizationFactory.create()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_authenticated(self):
        OrganizationFactory.create()
        response = self.client.get(self.url, user=self.user)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_closed_platform_anonymous(self):
        MemberPlatformSettings.objects.update(closed=True)
        try:
            response = self.client.get(self.url)
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        finally:
            MemberPlatformSettings.objects.update(closed=False)

    def test_closed_platform_authenticated(self):
        MemberPlatformSettings.objects.update(closed=True)
        try:
            response = self.client.get(self.url, user=self.user)
            self.assertEqual(response.status_code, status.HTTP_200_OK)
        finally:
            MemberPlatformSettings.objects.update(closed=False)

    # Listing and serialization

    def test_list(self):
        organizations = OrganizationFactory.create_batch(3)

        self.search()
        self.assertFound(organizations)

    def test_list_excludes_archived(self):
        organizations = OrganizationFactory.create_batch(2)
        OrganizationFactory.create(archived=True)

        self.search()
        self.assertFound(organizations)

    def test_archive_updates_index(self):
        organization = OrganizationFactory.create()

        self.search()
        self.assertFound([organization])

        organization.archived = True
        organization.save()

        self.search()
        self.assertFound([])

    def test_list_empty(self):
        self.search()
        self.assertFound([])
        self.assertEqual(self.data['data'], [])

    def test_attributes(self):
        organization = OrganizationFactory.create(
            name='Red Cross',
            slogan='Helping people in need',
            website='https://example.com',
            image=ImageFactory.create(file__from_path=TEST_IMAGE),
            logo=ImageFactory.create(file__from_path=TEST_IMAGE),
        )

        organization.refresh_from_db()
        for field in (organization.image, organization.logo):
            self.assertTrue(field.file.name.endswith('.png'))
            self.assertTrue(field.file.storage.exists(field.file.name))

        self.search()
        result = self.get_result(organization)

        self.assertEqual(result['type'], 'organizations/preview')
        self.assertEqual(result['id'], str(organization.pk))

        attributes = result['attributes']
        self.assertEqual(attributes['name'], 'Red Cross')
        self.assertEqual(attributes['slug'], organization.slug)
        self.assertEqual(attributes['slogan'], 'Helping people in need')
        self.assertEqual(attributes['website'], 'https://example.com')
        self.assertEqual(attributes['verified'], False)
        self.assertEqual(attributes['activity-count'], {'succeeded': 0, 'open': 0})

        image = attributes['image']
        self.assertTrue(
            image.startswith(reverse('organization-image', args=(organization.pk, '600x337')) + '?_=')
        )

        logo = attributes['logo']
        self.assertTrue(
            logo.startswith(reverse('organization-logo', args=(organization.pk, '600x337')) + '?_=')
        )

        response = self.client.get(image)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response = self.client.get(logo)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.assertIn('created', result['meta'])

    def test_activity_counts(self):
        organization = OrganizationFactory.create()

        DeadlineActivityFactory.create_batch(2, organization=organization, status='open')
        DeadlineActivityFactory.create(organization=organization, status='running')
        DeadlineActivityFactory.create(organization=organization, status='succeeded')
        DeadlineActivityFactory.create(organization=organization, status='draft')
        DeadlineActivityFactory.create(organization=organization, status='cancelled')
        DeadlineActivityFactory.create(organization=OrganizationFactory.create(), status='open')

        self.search()
        attributes = self.get_result(organization)['attributes']

        self.assertEqual(attributes['activity-count'], {'succeeded': 1, 'open': 3})

    def test_activity_count_updates_index(self):
        organization = OrganizationFactory.create()
        activity = DeadlineActivityFactory.create(organization=organization, status='open')

        self.search()
        attributes = self.get_result(organization)['attributes']
        self.assertEqual(attributes['activity-count'], {'succeeded': 0, 'open': 1})

        activity.status = 'succeeded'
        activity.save()

        self.search()
        attributes = self.get_result(organization)['attributes']
        self.assertEqual(attributes['activity-count'], {'succeeded': 1, 'open': 0})

    def test_update_organization_updates_index(self):
        organization = OrganizationFactory.create(name='Old name')

        organization.name = 'New name'
        organization.save()

        self.search()
        self.assertEqual(self.get_result(organization)['attributes']['name'], 'New name')

    def test_delete_organization_removes_from_index(self):
        organization = OrganizationFactory.create()
        other = OrganizationFactory.create()

        organization.delete()

        self.search()
        self.assertFound([other])

    def test_search_name(self):
        matching = OrganizationFactory.create(name='Red Cross')
        OrganizationFactory.create(name='Salvation Army', slogan='Something else')

        self.search('Red Cross')
        self.assertFound([matching])

    def test_search_name_prefix(self):
        matching = OrganizationFactory.create(name='Greenpeace')
        OrganizationFactory.create(name='Salvation Army', slogan='Something else')

        self.search('Greenp')
        self.assertFound([matching])

    def test_search_name_case_insensitive(self):
        matching = OrganizationFactory.create(name='Greenpeace')
        OrganizationFactory.create(name='Salvation Army', slogan='Something else')

        self.search('greenpeace')
        self.assertFound([matching])

    def test_search_slogan(self):
        matching = OrganizationFactory.create(name='Foo', slogan='Saving the oceans')
        OrganizationFactory.create(name='Bar', slogan='Something else')

        self.search('oceans')
        self.assertFound([matching])

    def test_search_story(self):
        matching = OrganizationFactory.create(
            name='Foo',
            story=json.dumps({'html': '<p>We plant trees in the rainforest</p>', 'delta': ''})
        )
        OrganizationFactory.create(name='Bar', slogan='Something else')

        self.search('rainforest')
        self.assertFound([matching])

    def test_search_ranks_name_first(self):
        in_slogan = OrganizationFactory.create(name='Foo', slogan='We love kittens')
        in_name = OrganizationFactory.create(name='Kittens united', slogan='Something else')

        self.search('kittens')
        self.assertFound([in_slogan, in_name])
        self.assertEqual(self.data['data'][0]['id'], str(in_name.pk))

    def test_search_no_match(self):
        OrganizationFactory.create(name='Red Cross')

        self.search('nonexistent')
        self.assertFound([])

    def test_search_empty(self):
        organizations = OrganizationFactory.create_batch(2)

        self.search('')
        self.assertFound(organizations)

    def test_sort_default_name(self):
        charlie = OrganizationFactory.create(name='charlie')
        alpha = OrganizationFactory.create(name='Alpha')
        bravo = OrganizationFactory.create(name='Bravo')

        self.search()
        self.assertEqual(
            [item['id'] for item in self.data['data']],
            [str(alpha.pk), str(bravo.pk), str(charlie.pk)]
        )

    def test_sort_name_descending(self):
        charlie = OrganizationFactory.create(name='charlie')
        alpha = OrganizationFactory.create(name='Alpha')
        bravo = OrganizationFactory.create(name='Bravo')

        self.search(sort='-name')
        self.assertEqual(
            [item['id'] for item in self.data['data']],
            [str(charlie.pk), str(bravo.pk), str(alpha.pk)]
        )

    def test_sort_created(self):
        newest = OrganizationFactory.create(created=now() - timedelta(days=1))
        oldest = OrganizationFactory.create(created=now() - timedelta(days=10))
        middle = OrganizationFactory.create(created=now() - timedelta(days=5))

        self.search(sort='created')
        self.assertEqual(
            [item['id'] for item in self.data['data']],
            [str(oldest.pk), str(middle.pk), str(newest.pk)]
        )

    def test_sort_created_descending(self):
        newest = OrganizationFactory.create(created=now() - timedelta(days=1))
        oldest = OrganizationFactory.create(created=now() - timedelta(days=10))
        middle = OrganizationFactory.create(created=now() - timedelta(days=5))

        self.search(sort='-created')
        self.assertEqual(
            [item['id'] for item in self.data['data']],
            [str(newest.pk), str(middle.pk), str(oldest.pk)]
        )

    def test_sort_unknown_falls_back_to_default(self):
        beta = OrganizationFactory.create(name='Beta')
        alpha = OrganizationFactory.create(name='Alpha')

        self.search(sort='foo')
        self.assertEqual(
            [item['id'] for item in self.data['data']],
            [str(alpha.pk), str(beta.pk)]
        )

    # Pagination

    def test_pagination(self):
        organizations = OrganizationFactory.create_batch(10)

        self.search()
        self.assertEqual(self.data['meta']['pagination']['count'], 10)
        self.assertEqual(self.data['meta']['pagination']['pages'], 2)
        self.assertEqual(len(self.data['data']), 8)
        self.assertIsNotNone(self.data['links']['next'])

        first_page = set(item['id'] for item in self.data['data'])

        self.search(**{'page[number]': 2})
        self.assertEqual(len(self.data['data']), 2)
        self.assertIsNone(self.data['links']['next'])

        second_page = set(item['id'] for item in self.data['data'])

        self.assertFalse(first_page & second_page)
        self.assertEqual(
            first_page | second_page,
            set(str(organization.pk) for organization in organizations)
        )

    def test_pagination_with_search(self):
        matching = OrganizationFactory.create_batch(9, slogan='Saving the oceans')
        OrganizationFactory.create_batch(3, slogan='Something else')

        self.search('oceans')
        self.assertEqual(self.data['meta']['pagination']['count'], len(matching))
        self.assertEqual(len(self.data['data']), 8)

    def test_facets_empty(self):
        OrganizationFactory.create()

        self.search()
        self.assertEqual(self.data['meta']['facets'], {})


class OrganizationImageTestCase(OrganizationsEndpointTestCase):
    """
    Test the logo and image relationships of an organization and their content endpoints.

    Endpoints:
      /api/organizations/{pk}/logo/{size}
      /api/organizations/{pk}/image/{size}
    """

    def setUp(self):
        super().setUp()
        self.url = reverse('organization_detail', kwargs={'pk': self.organization_1.pk})

    def upload_image(self, user):
        with open(TEST_IMAGE, 'rb') as test_file:
            response = self.client.post(
                reverse('image-list'),
                test_file.read(),
                content_type='image/png',
                HTTP_CONTENT_DISPOSITION='attachment; filename="some_file.png"',
                user=user
            )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        return response.json()['data']['id']

    def patch(self, relationships, user):
        data = {
            'data': {
                'id': self.organization_1.pk,
                'type': 'organizations',
                'relationships': dict(
                    (name, {'data': {'type': 'images', 'id': image_id} if image_id else None})
                    for name, image_id in relationships.items()
                )
            }
        }
        return self.client.patch(
            self.url,
            json.dumps(data),
            content_type='application/vnd.api+json',
            user=user
        )

    def test_get_without_images(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        relationships = response.json()['data']['relationships']
        self.assertIsNone(relationships['logo']['data'])
        self.assertIsNone(relationships['image']['data'])
        self.assertNotIn('cover-image', response.json()['data']['attributes'])

    def test_get_with_images(self):
        self.organization_1.logo = ImageFactory.create(owner=self.user_1)
        self.organization_1.image = ImageFactory.create(owner=self.user_1)
        self.organization_1.save()

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        relationships = response.json()['data']['relationships']
        self.assertEqual(relationships['logo']['data']['id'], str(self.organization_1.logo.pk))
        self.assertEqual(relationships['image']['data']['id'], str(self.organization_1.image.pk))

        included = dict(
            (resource['id'], resource) for resource in response.json()['included']
            if resource['type'] == 'images'
        )

        logo = included[str(self.organization_1.logo.pk)]
        self.assertEqual(
            set(logo['attributes']['links'].keys()),
            {'original', 'email', 'small', 'square', 'large'}
        )
        self.assertTrue(
            logo['attributes']['links']['large'].startswith(
                reverse('organization-logo', args=(self.organization_1.pk, '600x337'))
            )
        )

        image = included[str(self.organization_1.image.pk)]
        self.assertEqual(
            set(image['attributes']['links'].keys()),
            {'original', 'preview', 'small', 'large', 'cover'}
        )
        self.assertTrue(
            image['attributes']['links']['cover'].startswith(
                reverse('organization-image', args=(self.organization_1.pk, '1280x720'))
            )
        )

    def test_set_images(self):
        logo_id = self.upload_image(self.user_1)
        image_id = self.upload_image(self.user_1)

        response = self.patch({'logo': logo_id, 'image': image_id}, self.user_1)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        relationships = response.json()['data']['relationships']
        self.assertEqual(relationships['logo']['data']['id'], logo_id)
        self.assertEqual(relationships['image']['data']['id'], image_id)

        self.organization_1.refresh_from_db()
        self.assertEqual(str(self.organization_1.logo.pk), logo_id)
        self.assertEqual(str(self.organization_1.image.pk), image_id)

        logo = get_first_included_by_type(response, 'images')
        response = self.client.get(logo['attributes']['links']['large'])
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'image/png')

    def test_remove_images(self):
        self.organization_1.logo = ImageFactory.create(owner=self.user_1)
        self.organization_1.image = ImageFactory.create(owner=self.user_1)
        self.organization_1.save()

        response = self.patch({'logo': None, 'image': None}, self.user_1)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        self.organization_1.refresh_from_db()
        self.assertIsNone(self.organization_1.logo)
        self.assertIsNone(self.organization_1.image)

    def test_set_images_not_owner(self):
        image_id = self.upload_image(self.user_2)

        response = self.patch({'logo': image_id}, self.user_2)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        self.organization_1.refresh_from_db()
        self.assertIsNone(self.organization_1.logo)

    def test_content(self):
        organization = OrganizationFactory.create(
            image=ImageFactory.create(file__from_path=TEST_IMAGE),
            logo=ImageFactory.create(file__from_path=TEST_IMAGE),
        )

        for name, size in (('organization-image', '600x337'), ('organization-logo', '600x337')):
            response = self.client.get(reverse(name, args=(organization.pk, size)))
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response['Content-Type'], 'image/png')

    def test_content_crops_image_but_not_logo(self):
        organization = OrganizationFactory.create(
            image=ImageFactory.create(file__from_path=TEST_IMAGE, cropbox='0,19,94,72'),
            logo=ImageFactory.create(file__from_path=TEST_IMAGE, cropbox='0,19,94,72'),
        )

        for name, size, cropbox in (
            ('organization-image', '600x337', (0, 19, 94, 72)),
            ('organization-logo', '600x600', None),
        ):
            with mock.patch('bluebottle.files.views.get_thumbnail', wraps=get_thumbnail) as thumbnail:
                response = self.client.get(reverse(name, args=(organization.pk, size)))

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(thumbnail.call_args.kwargs['cropbox'], cropbox)

    def test_content_logo_square_size_not_centre_cropped(self):
        organization = OrganizationFactory.create(
            logo=ImageFactory.create(file__from_path=TEST_IMAGE, cropbox='0,19,94,72'),
        )

        with mock.patch('bluebottle.files.views.get_thumbnail', wraps=get_thumbnail) as thumbnail:
            response = self.client.get(reverse('organization-logo', args=(organization.pk, '200x200')))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn('crop', thumbnail.call_args.kwargs)

    def test_content_invalid_size(self):
        organization = OrganizationFactory.create(
            image=ImageFactory.create(file__from_path=TEST_IMAGE),
            logo=ImageFactory.create(file__from_path=TEST_IMAGE),
        )

        for name in ('organization-image', 'organization-logo'):
            response = self.client.get(reverse(name, args=(organization.pk, '123x456')))
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    @override_settings(RANDOM_IMAGE_PROVIDER=None)
    def test_content_no_image(self):
        for name, size in (('organization-image', '600x337'), ('organization-logo', '600x337')):
            response = self.client.get(reverse(name, args=(self.organization_1.pk, size)))
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class OrganizationDashboardTestCase(OrganizationsEndpointTestCase):
    """
    Endpoint: /api/organizations/{pk}/dashboard
    """

    def setUp(self):
        super().setUp()
        self.url = reverse('organization_dashboard', kwargs={'pk': self.organization_1.pk})
        self.member = BlueBottleUserFactory.create()
        OrganizationMemberFactory.create(
            organization=self.organization_1, member=self.member, role='member'
        )

    def test_anonymous(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_member(self):
        response = self.client.get(self.url, user=self.user_2)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_member_of_other_organization(self):
        response = self.client.get(
            reverse('organization_dashboard', kwargs={'pk': self.organization_2.pk}),
            user=self.member
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_staff(self):
        staff = BlueBottleUserFactory.create(is_staff=True)
        response = self.client.get(self.url, user=staff)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_empty(self):
        response = self.client.get(self.url, user=self.member)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(
            data['status_counts'],
            {'draft': 0, 'open': 0, 'full': 0, 'succeeded': 0, 'other': 0}
        )
        self.assertEqual(data['pending_registrations'], 0)
        self.assertEqual(len(data['hours_by_month']), 12)
        self.assertTrue(all(item['hours'] == 0 for item in data['hours_by_month']))
        self.assertEqual(data['themes'], [])
        self.assertEqual(data['partners'], [])

    def test_status_counts(self):
        for activity_status, count in (
            ('draft', 2), ('needs_work', 1), ('open', 3), ('running', 1),
            ('full', 1), ('succeeded', 2), ('partially_funded', 1), ('failed', 1),
        ):
            for _i in range(count):
                DeedFactory.create(organization=self.organization_1, status=activity_status)
        DeedFactory.create(organization=self.organization_2, status='open')

        response = self.client.get(self.url, user=self.member)

        self.assertEqual(
            response.json()['status_counts'],
            {'draft': 3, 'open': 4, 'full': 1, 'succeeded': 3, 'other': 1}
        )

    def test_pending_registrations(self):
        activity = DeadlineActivityFactory.create(organization=self.organization_1, status='open')
        other_activity = DeadlineActivityFactory.create(
            organization=self.organization_2, status='open'
        )
        for target, registration_status in (
            (activity, 'new'), (activity, 'new'), (activity, 'accepted'), (other_activity, 'new')
        ):
            registration = DeadlineRegistrationFactory.create(activity=target)
            Registration.objects.filter(pk=registration.pk).update(status=registration_status)

        response = self.client.get(self.url, user=self.member)

        self.assertEqual(response.json()['pending_registrations'], 2)

    def test_hours_by_month(self):
        activity = DeadlineActivityFactory.create(organization=self.organization_1, status='open')
        other_activity = DeadlineActivityFactory.create(
            organization=self.organization_2, status='open'
        )
        participant = DeadlineParticipantFactory.create(activity=activity)
        other_participant = DeadlineParticipantFactory.create(activity=other_activity)
        TimeContribution.objects.all().delete()
        current = now()
        last_year = current - timedelta(days=400)
        for contributor, contribution_status, value, start in (
            (participant, 'succeeded', 3, current),
            (participant, 'succeeded', 2, current),
            (participant, 'failed', 5, current),
            (participant, 'succeeded', 7, last_year),
            (other_participant, 'succeeded', 11, current),
        ):
            contribution = TimeContributionFactory.create(
                contributor=contributor, value=timedelta(hours=value), start=start
            )
            TimeContribution.objects.filter(pk=contribution.pk).update(status=contribution_status)

        response = self.client.get(self.url, user=self.member)

        hours = response.json()['hours_by_month']
        self.assertEqual(len(hours), 12)
        self.assertEqual(hours[-1], {'month': current.strftime('%Y-%m'), 'hours': 5.0})
        self.assertEqual(sum(item['hours'] for item in hours), 5.0)
        self.assertEqual(hours, sorted(hours, key=lambda item: item['month']))

    def test_themes(self):
        theme = ThemeFactory.create(name='Education')
        other_theme = ThemeFactory.create(name='Health')
        DeedFactory.create(organization=self.organization_1, theme=theme)
        DeedFactory.create(organization=self.organization_1, theme=theme)
        DeedFactory.create(organization=self.organization_1, theme=other_theme)
        DeedFactory.create(organization=self.organization_2, theme=other_theme)

        response = self.client.get(self.url, user=self.member)

        self.assertEqual(
            response.json()['themes'],
            [{'name': 'Education', 'count': 2}, {'name': 'Health', 'count': 1}]
        )

    def test_partners(self):
        host = self.organization_3
        host.logo = ImageFactory.create(file__from_path=TEST_IMAGE)
        host.save()
        DeedFactory.create(organization=self.organization_1, host_organization=host)
        DeedFactory.create(organization=self.organization_1, host_organization=host)
        DeedFactory.create(organization=self.organization_4, host_organization=self.organization_1)
        DeedFactory.create(organization=self.organization_1)

        response = self.client.get(self.url, user=self.member)

        partners = response.json()['partners']
        self.assertEqual(len(partners), 2)
        host_data, hosted_data = partners
        self.assertEqual(host_data['id'], host.pk)
        self.assertEqual(host_data['name'], host.name)
        self.assertEqual(host_data['shared_activities'], 2)
        self.assertEqual(host_data['hosted_activities'], 0)
        self.assertTrue(
            host_data['logo'].startswith(reverse('organization-logo', args=(host.pk, '600x337')))
        )
        self.assertEqual(hosted_data['id'], self.organization_4.pk)
        self.assertEqual(hosted_data['shared_activities'], 0)
        self.assertEqual(hosted_data['hosted_activities'], 1)
        self.assertIsNone(hosted_data['logo'])


class OrganizationMemberActivityPermissionsTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.client = JSONAPITestClient()
        self.organization = OrganizationFactory.create()
        self.member = BlueBottleUserFactory.create()
        OrganizationMemberFactory.create(
            organization=self.organization, member=self.member, role='member'
        )
        self.outsider = BlueBottleUserFactory.create()
        self.activity = DateActivityFactory.create(
            owner=BlueBottleUserFactory.create(),
            organization=self.organization,
        )
        self.url = reverse('date-detail', args=(self.activity.pk,))
        self.data = {
            'data': {
                'type': 'activities/time-based/dates',
                'id': str(self.activity.pk),
                'attributes': {'title': 'Updated by the organisation'},
            }
        }

    def test_member_can_update_activity_of_organization(self):
        response = self.client.patch(self.url, data=self.data, user=self.member)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.title, 'Updated by the organisation')

    def test_member_can_update_activity_of_initiative_organization(self):
        initiative = InitiativeFactory.create(organization=self.organization, has_organization=True)
        activity = DateActivityFactory.create(
            owner=BlueBottleUserFactory.create(), initiative=initiative, organization=None
        )
        data = {
            'data': {
                'type': 'activities/time-based/dates',
                'id': str(activity.pk),
                'attributes': {'title': 'Updated via initiative'},
            }
        }
        response = self.client.patch(
            reverse('date-detail', args=(activity.pk,)), data=data, user=self.member
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_outsider_cannot_update_activity(self):
        response = self.client.patch(self.url, data=self.data, user=self.outsider)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_member_of_other_organization_cannot_update_activity(self):
        other = BlueBottleUserFactory.create()
        OrganizationMemberFactory.create(
            organization=OrganizationFactory.create(), member=other, role='manager'
        )
        response = self.client.patch(self.url, data=self.data, user=other)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
