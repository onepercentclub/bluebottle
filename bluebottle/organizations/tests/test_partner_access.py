import json

from django.contrib.auth.models import Group
from django.urls import reverse
from rest_framework import status

from bluebottle.deeds.tests.factories import DeedFactory
from bluebottle.initiatives.tests.factories import InitiativeFactory
from bluebottle.organizations.models import OrganizationMember
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.organizations import OrganizationFactory, OrganizationMemberFactory
from bluebottle.test.utils import APITestCase
from bluebottle.time_based.tests.factories import DateActivityFactory


def make_partner(organization=None):
    partner = BlueBottleUserFactory.create()
    partner.groups.set([Group.objects.get_or_create(name='Partner')[0]])
    if organization:
        OrganizationMemberFactory.create(member=partner, organization=organization)
    return partner


class PartnerAccessTestCase(APITestCase):
    def setUp(self):
        super().setUp()
        self.organization = OrganizationFactory.create()
        self.colleague = BlueBottleUserFactory.create()
        self.partner = make_partner(self.organization)

    def patch_title(self, obj, resource_type, user):
        return self.client.patch(
            self.url,
            json.dumps({
                'data': {
                    'type': resource_type,
                    'id': str(obj.pk),
                    'attributes': {'title': 'Changed'},
                }
            }),
            user=user
        )


class PartnerGroupMemberTestCase(PartnerAccessTestCase):
    def test_partner_with_organization(self):
        self.assertTrue(self.partner.is_partner)
        self.assertEqual(self.partner.partner_group_organization, self.organization)

    def test_partner_without_organization(self):
        partner = make_partner()

        self.assertTrue(partner.is_partner)
        self.assertIsNone(partner.partner_group_organization)

    def test_member_with_organization_not_in_group(self):
        OrganizationMemberFactory.create(member=self.colleague, organization=self.organization)

        self.assertFalse(self.colleague.is_partner)
        self.assertIsNone(self.colleague.partner_group_organization)


class PartnerInitiativeAccessTestCase(PartnerAccessTestCase):
    def setUp(self):
        super().setUp()
        self.initiative = InitiativeFactory.create(
            owner=self.colleague, organization=self.organization, has_organization=True,
            status='approved'
        )
        self.url = reverse('initiative-detail', args=(self.initiative.pk,))

    def test_get_linked_initiative(self):
        self.perform_get(user=self.partner)
        self.assertStatus(status.HTTP_200_OK)

    def test_get_initiative_of_other_organization(self):
        self.initiative.organization = OrganizationFactory.create()
        self.initiative.save()
        self.assertIsNotNone(self.initiative.organization)

        self.perform_get(user=self.partner)
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_get_initiative_without_organization(self):
        initiative = InitiativeFactory.create(
            owner=self.colleague, has_organization=False, status='approved'
        )
        self.url = reverse('initiative-detail', args=(initiative.pk,))

        self.perform_get(user=self.partner)
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_get_without_organization_membership(self):
        OrganizationMember.objects.filter(member=self.partner).delete()

        self.perform_get(user=self.partner)
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_get_organization_member_outside_partner_group(self):
        member = BlueBottleUserFactory.create()
        member.groups.clear()
        OrganizationMemberFactory.create(member=member, organization=self.organization)

        self.perform_get(user=member)
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_cannot_manage(self):
        response = self.patch_title(self.initiative, 'initiatives', self.partner)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        self.initiative.refresh_from_db()
        self.assertNotEqual(self.initiative.title, 'Changed')

    def test_activity_manager_can_still_manage(self):
        self.initiative.activity_managers.add(self.partner)

        response = self.patch_title(self.initiative, 'initiatives', self.partner)
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class PartnerActivityAccessTestCase(PartnerAccessTestCase):
    def setUp(self):
        super().setUp()
        self.initiative = InitiativeFactory.create(owner=self.colleague, status='approved')

    def create_deed(self, **kwargs):
        deed = DeedFactory.create(owner=self.colleague, initiative=self.initiative, **kwargs)
        self.url = reverse('deed-detail', args=(deed.pk,))
        return deed

    def test_get_activity_linked_directly(self):
        self.create_deed(organization=self.organization)

        self.perform_get(user=self.partner)
        self.assertStatus(status.HTTP_200_OK)

    def test_get_activity_linked_through_initiative(self):
        self.initiative.organization = self.organization
        self.initiative.has_organization = True
        self.initiative.save()
        activity = DateActivityFactory.create(owner=self.colleague, initiative=self.initiative)
        self.url = reverse('date-detail', args=(activity.pk,))

        self.perform_get(user=self.partner)
        self.assertStatus(status.HTTP_200_OK)

    def test_get_activity_of_other_organization(self):
        self.create_deed(organization=OrganizationFactory.create())

        self.perform_get(user=self.partner)
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_get_unlinked_activity(self):
        self.create_deed()

        self.perform_get(user=self.partner)
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_cannot_manage(self):
        deed = self.create_deed(organization=self.organization)

        response = self.patch_title(deed, 'activities/deeds', self.partner)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_cannot_delete(self):
        self.create_deed(organization=self.organization)

        response = self.client.delete(self.url, user=self.partner)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_activity_manager_can_still_manage(self):
        deed = self.create_deed(organization=self.organization)
        self.initiative.activity_managers.add(self.partner)

        response = self.patch_title(deed, 'activities/deeds', self.partner)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
