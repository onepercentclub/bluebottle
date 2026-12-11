import json

from bluebottle.clients import properties
from bluebottle.deeds.tests.factories import DeedFactory
from bluebottle.initiatives.tests.factories import InitiativeFactory
from bluebottle.initiatives.utils import migrate_initiative_to_organization
from bluebottle.organizations.models import Organization, OrganizationMember
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.organizations import OrganizationFactory, OrganizationMemberFactory
from bluebottle.test.utils import BluebottleTestCase


class MigrateInitiativeToOrganizationTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.owner = BlueBottleUserFactory.create()
        self.initiative = InitiativeFactory.create(
            title='Dharma Initiative',
            pitch='Making the island better',
            story=json.dumps({'html': '<p>We study the island</p>', 'delta': ''}),
            owner=self.owner,
        )

    def test_owner_becomes_manager(self):
        organization = migrate_initiative_to_organization(self.initiative)

        membership = organization.members.get()
        self.assertEqual(membership.member, self.owner)
        self.assertEqual(membership.role, OrganizationMember.Roles.manager)

    def test_owner_already_in_other_organization(self):
        OrganizationMemberFactory.create(member=self.owner, organization=OrganizationFactory.create())

        organization = migrate_initiative_to_organization(self.initiative)

        self.assertFalse(organization.members.exists())

    def test_migrate_twice_keeps_single_membership(self):
        migrate_initiative_to_organization(self.initiative)
        organization = migrate_initiative_to_organization(self.initiative)

        self.assertEqual(organization.members.count(), 1)

    def test_empty_pitch_and_story(self):
        self.initiative.pitch = ''
        self.initiative.story = ''
        self.initiative.save()

        organization = migrate_initiative_to_organization(self.initiative)
        organization = Organization.objects.get(pk=organization.pk)
        organization.set_current_language(properties.LANGUAGE_CODE)

        self.assertIsNone(organization.slogan)

    def test_without_activities(self):
        organization = migrate_initiative_to_organization(self.initiative)

        self.initiative.refresh_from_db()
        self.assertEqual(self.initiative.organization, organization)
        self.assertTrue(self.initiative.migrated_to_organization)

    def test_activities_of_all_types_are_moved(self):
        deeds = DeedFactory.create_batch(2, initiative=self.initiative)

        organization = migrate_initiative_to_organization(self.initiative)

        for deed in deeds:
            deed.refresh_from_db()
            self.assertEqual(deed.organization, organization)

    def test_existing_organization_with_other_name_is_replaced(self):
        partner = OrganizationFactory.create(name='Partner')
        self.initiative.organization = partner
        self.initiative.has_organization = True
        self.initiative.save()

        organization = migrate_initiative_to_organization(self.initiative)

        self.assertNotEqual(organization, partner)
        self.assertEqual(organization.name, 'Dharma Initiative')
