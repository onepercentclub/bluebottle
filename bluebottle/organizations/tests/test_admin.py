from io import BytesIO

from django.contrib.admin.models import LogEntry
from django.contrib.admin.sites import site
from django.core.files import File
from django.urls import reverse

from bluebottle.activity_links.tests.factories import LinkedDeedFactory
from bluebottle.activity_pub.models import Accept, Follow, Following, Move, Tombstone
from bluebottle.activity_pub.tests.factories import FollowFactory
from bluebottle.activity_pub.tests.factories import OrganizationFactory as ActorFactory
from bluebottle.activity_pub.utils import get_platform_actor
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.deeds.tests.factories import DeedFactory
from bluebottle.initiatives.tests.factories import InitiativeFactory
from bluebottle.organizations.models import Organization, OrganizationMember
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.organizations import (
    OrganizationFactory, OrganizationMemberFactory
)
from bluebottle.test.utils import BluebottleAdminTestCase


class OrganizationAdminTestCase(BluebottleAdminTestCase):

    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)

    def test_admin_create_organization_without_website(self):
        url = reverse('admin:organizations_organization_changelist')
        page = self.app.get(url)
        page = page.click('Add organisation')
        form = page.forms['organization_form']
        form['name'] = 'Dharma Initiative'
        page = form.submit()
        self.assertEqual(Organization.objects.count(), 0)
        self.assertEqual(page.html.find("p", {'class': 'errornote'}).text.strip(), 'Please correct the error below.')

    def test_admin_create_organization(self):
        url = reverse('admin:organizations_organization_changelist')
        page = self.app.get(url)
        page = page.click('Add organisation')
        form = page.forms['organization_form']
        form['name'] = 'Dharma Initiative'
        form['website'] = 'http://dharma.in'
        page = form.submit().follow()
        self.assertEqual(Organization.objects.count(), 1)
        self.assertIsNone(page.html.find("p", {'class': 'errornote'}))

    def test_view_on_site_link(self):
        organization = OrganizationFactory.create(
            name='Dharma Initiative',
            website='http://dharma.in',
        )
        url = reverse(
            'admin:organizations_organization_change',
            args=(organization.pk,),
        )
        page = self.app.get(url)
        self.assertIn('View on site', page.text)
        self.assertTrue(page.html.find('a', {'class': 'viewsitelink'}))
        self.assertEqual(
            organization.get_absolute_url(),
            'http://test.localhost/en/organizations/{}/{}/activities/list'.format(
                organization.pk,
                organization.slug,
            ),
        )

    def changelist(self, **params):
        return self.app.get(
            reverse('admin:organizations_organization_changelist'), params
        )

    def test_changelist_hides_archived_by_default(self):
        OrganizationFactory.create(name='Active org', website='http://active.org')
        OrganizationFactory.create(name='Archived org', website='http://archived.org', archived=True)

        page = self.changelist()
        self.assertIn('Active org', page.text)
        self.assertNotIn('Archived org', page.text)

    def test_changelist_filter_archived(self):
        OrganizationFactory.create(name='Active org', website='http://active.org')
        OrganizationFactory.create(name='Archived org', website='http://archived.org', archived=True)

        page = self.changelist(archived='1')
        self.assertNotIn('Active org', page.text)
        self.assertIn('Archived org', page.text)

    def test_changelist_filter_all(self):
        OrganizationFactory.create(name='Active org', website='http://active.org')
        OrganizationFactory.create(name='Archived org', website='http://archived.org', archived=True)

        page = self.changelist(archived='all')
        self.assertIn('Active org', page.text)
        self.assertIn('Archived org', page.text)

    def test_archived_filter_defaults_to_no(self):
        page = self.changelist()
        selected = page.html.find('li', {'class': 'selected'})
        self.assertIsNotNone(selected)
        self.assertEqual(selected.text.strip(), 'No')

    def test_archive_action(self):
        active = OrganizationFactory.create(name='Active org', website='http://active.org')
        other = OrganizationFactory.create(name='Other org', website='http://other.org')

        page = self.changelist()
        form = page.forms['changelist-form']
        form['action'] = 'archive_organizations'
        form['_selected_action'] = [str(active.pk)]
        response = form.submit().follow(extra_environ={'wsgi.url_scheme': 'https'})

        active.refresh_from_db()
        other.refresh_from_db()
        self.assertTrue(active.archived)
        self.assertFalse(other.archived)
        messages = [str(message) for message in response.context['messages']]
        self.assertEqual(messages, ['1 organization archived.'])

    def test_linked_activities_inline(self):
        self.app.set_user(self.superuser)
        organization = OrganizationFactory.create(
            name='Dharma Initiative',
            website='http://dharma.in',
        )
        linked = LinkedDeedFactory.create(host_organization=organization, title='Linked hatch')
        other = LinkedDeedFactory.create(title='Somebody else')
        page = self.app.get(
            reverse('admin:organizations_organization_change', args=(organization.pk,))
        )
        self.assertIn('Linked hatch', page.text)
        self.assertNotIn('Somebody else', page.text)
        self.assertIn(
            reverse('admin:activity_links_linkeddeed_change', args=(linked.pk,)), page.text
        )
        self.assertNotEqual(linked.pk, other.pk)

    def test_color_contrast_preview(self):
        organization = OrganizationFactory.create(
            name='Dharma Initiative',
            website='http://dharma.in',
            color='#00305E',
        )
        url = reverse(
            'admin:organizations_organization_change',
            args=(organization.pk,),
        )
        page = self.app.get(url)
        self.assertTrue(page.html.find(attrs={'data-field-id': 'id_color'}))
        self.assertTrue(page.html.find(id='id_color'))
        self.assertIn('solid_color_contrast.js', page.text)

    def change_page(self, organization):
        return self.app.get(
            reverse('admin:organizations_organization_change', args=(organization.pk,))
        )

    def test_no_members_inline_on_add_form(self):
        page = self.app.get(reverse('admin:organizations_organization_add'))
        self.assertNotIn('members-TOTAL_FORMS', page.text)

    def test_members_inline_lists_members(self):
        organization = OrganizationFactory.create(website='http://dharma.in')
        membership = OrganizationMemberFactory.create(organization=organization)

        form = self.change_page(organization).forms['organization_form']

        self.assertEqual(form['members-0-member'].value, str(membership.member.pk))
        self.assertEqual(form['members-0-role'].value, OrganizationMember.Roles.member)

    def test_staff_can_add_member(self):
        organization = OrganizationFactory.create(website='http://dharma.in')
        member = BlueBottleUserFactory.create()

        form = self.change_page(organization).forms['organization_form']
        self.admin_add_inline_form_entry(form, 'members')
        form['members-0-member'] = member.pk
        form['members-0-role'] = OrganizationMember.Roles.member
        form.submit().follow()

        membership = OrganizationMember.objects.get()
        self.assertEqual(membership.member, member)
        self.assertEqual(membership.organization, organization)
        self.assertEqual(member.organization, organization)

    def test_staff_can_remove_member(self):
        organization = OrganizationFactory.create(website='http://dharma.in')
        membership = OrganizationMemberFactory.create(organization=organization)

        form = self.change_page(organization).forms['organization_form']
        form['members-0-DELETE'] = True
        form.submit().follow()

        self.assertEqual(OrganizationMember.objects.count(), 0)
        self.assertIsNone(membership.member.organization)

    def test_cannot_add_member_of_other_organization(self):
        other = OrganizationMemberFactory.create()
        organization = OrganizationFactory.create(website='http://dharma.in')

        form = self.change_page(organization).forms['organization_form']
        self.admin_add_inline_form_entry(form, 'members')
        form['members-0-member'] = other.member.pk
        form['members-0-role'] = OrganizationMember.Roles.member
        page = form.submit()

        self.assertIn('This member already belongs to another organisation.', page.text)
        self.assertEqual(OrganizationMember.objects.filter(organization=organization).count(), 0)
        self.assertEqual(OrganizationMember.objects.get(), other)


class OrganizationAdminFollowsTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        site_settings = SitePlatformSettings.load()
        with open('./bluebottle/utils/tests/test_images/upload.svg', 'rb') as image:
            site_settings.logo = File(BytesIO(image.read()), name='upload.svg')
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()

        self.organization = OrganizationFactory.create(name='Partner platform')
        self.ap_organization = ActorFactory.create(
            iri='http://example.com/organization/partner',
            name='Partner platform',
            adopted=self.organization,
        )
        self.url = reverse('admin:organizations_organization_change', args=(self.organization.pk,))
        self.follow_url = reverse('admin:organizations_organization_follow', args=(self.organization.pk,))

        self.app.set_user(self.superuser)

    def test_no_follows(self):
        page = self.app.get(self.url)
        self.assertIn('No GoodUp Connect follows for this organisation', page.text)
        self.assertTrue(page.html.find('a', {'href': self.follow_url}))

    def test_follows_listed(self):
        following = Following.objects.create(object=self.ap_organization)
        follower = Follow.objects.create(actor=self.ap_organization, object=get_platform_actor())

        page = self.app.get(self.url)
        self.assertTrue(page.html.find(
            'a', {'href': reverse('admin:activity_pub_following_change', args=(following.pk,))}
        ))
        self.assertTrue(page.html.find(
            'a', {'href': reverse('admin:activity_pub_follower_change', args=(follower.pk,))}
        ))
        self.assertFalse(page.html.find('a', {'href': self.follow_url}))

    def test_follow(self):
        page = self.app.get(self.url).click('Follow', href=self.follow_url)
        form = [form for form in page.forms.values() if 'confirm' in form.fields][0]
        page = form.submit('confirm')

        following = Following.objects.get(actor=get_platform_actor(), object=self.ap_organization)
        self.assertRedirects(
            page, reverse('admin:activity_pub_following_change', args=(following.pk,))
        )
        self.assertEqual(following.recipients.get().actor, self.ap_organization)

    def test_follow_local_organization(self):
        local = SitePlatformSettings.load().organization
        page = self.app.get(reverse('admin:organizations_organization_change', args=(local.pk,)))
        self.assertFalse(page.html.find(
            'a', {'href': reverse('admin:organizations_organization_follow', args=(local.pk,))}
        ))

        self.app.post(reverse('admin:organizations_organization_follow', args=(local.pk,)))
        self.assertFalse(Following.objects.filter(object=local.activity_pub_model).exists())


class OrganizationAdminConnectTabTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)
        self.admin = site._registry[Organization]
        self.local_actor = ActorFactory.create(origin=OrganizationFactory.create())
        self.remote_actor = ActorFactory.create(iri='https://partner.example/organization/1')

    def page(self, organization):
        return self.app.get(
            reverse('admin:organizations_organization_change', args=(organization.pk,))
        )

    def test_no_tab_without_connect(self):
        organization = OrganizationFactory.create(website='http://dharma.in')
        page = self.page(organization)
        self.assertNotIn('field-connect_supplier', page.text)

    def test_local_actor(self):
        organization = self.local_actor.origin
        page = self.page(organization)
        self.assertIn('field-connect_supplier', page.text)
        self.assertEqual(str(self.admin.connect_local_actor(organization)), 'Yes')
        self.assertEqual(str(self.admin.connect_supplier(organization)), 'No')
        self.assertEqual(str(self.admin.connect_consumer(organization)), 'No')

    def test_remote_partner_without_connection(self):
        organization = self.remote_actor.adopted
        self.assertEqual(str(self.admin.connect_local_actor(organization)), 'No')
        self.assertEqual(str(self.admin.connect_supplier(organization)), 'No')
        self.assertEqual(str(self.admin.connect_consumer(organization)), 'No')

    def test_supplier(self):
        organization = self.remote_actor.adopted
        follow = FollowFactory.create(actor=self.local_actor, object=self.remote_actor)
        self.assertEqual(
            str(self.admin.connect_supplier(organization)), 'Yes, waiting for acceptance'
        )
        Accept.objects.create(object=follow, actor=self.remote_actor, iri='https://partner.example/accept/1')
        self.assertEqual(str(self.admin.connect_supplier(organization)), 'Yes')
        self.assertEqual(str(self.admin.connect_consumer(organization)), 'No')
        self.assertIn('field-connect_supplier', self.page(organization).text)

    def test_consumer(self):
        organization = self.remote_actor.adopted
        follow = FollowFactory.create(
            actor=self.remote_actor, object=self.local_actor, iri='https://partner.example/follow/1'
        )
        Accept.objects.create(object=follow, actor=self.local_actor)
        self.assertEqual(str(self.admin.connect_consumer(organization)), 'Yes')
        self.assertEqual(str(self.admin.connect_supplier(organization)), 'No')

    def test_shared_and_adopted_activities(self):
        organization = self.remote_actor.adopted
        self.assertEqual(self.admin.connect_shared_activities(organization), 0)
        self.assertEqual(self.admin.connect_adopted_activities(organization), 0)

        DeedFactory.create(host_organization=organization)
        self.assertEqual(self.admin.connect_adopted_activities(organization), 1)
        self.assertEqual(self.admin.connect_partner_activities(organization), 0)


class OrganizationMergeActionTestCase(BluebottleAdminTestCase):
    def setUp(self):
        super().setUp()
        Organization.objects.all().delete()
        self.client.force_login(self.superuser)
        self.url = reverse('admin:organizations_organization_changelist')
        self.first = OrganizationFactory.create(name='Samen voor Eindhoven', website='')
        self.second = OrganizationFactory.create(
            name='samenvooreindhoven', website='https://samen.nl', verified=True
        )

    def post(self, organizations, **data):
        # The changelist form sends `index`, the confirmation page does not
        if data.get('post') != 'yes':
            data['index'] = 0
        return self.client.post(
            self.url,
            dict(
                action='merge_list',
                _selected_action=[organization.pk for organization in organizations],
                **data
            ),
            format='multipart',
            follow=True
        )

    def test_needs_two_organizations(self):
        response = self.post([self.first])

        self.assertContains(response, 'Select at least 2 organisations to merge')
        self.assertEqual(Organization.objects.count(), 2)

    def test_shows_confirmation_page(self):
        DeedFactory.create(organization=self.second)
        response = self.post([self.first, self.second])

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Pick the organisation you want to keep')
        self.assertContains(response, 'name="target" value="{}"'.format(self.first.pk))
        self.assertContains(response, 'name="target" value="{}"'.format(self.second.pk))
        self.assertEqual(Organization.objects.count(), 2)

    def test_merge(self):
        deed = DeedFactory.create(organization=self.second)
        initiative = InitiativeFactory.create(organization=self.second, has_organization=True)

        response = self.post(
            [self.first, self.second], post='yes', target=str(self.second.pk)
        )

        self.assertContains(response, '1 organisations were merged into samenvooreindhoven')
        self.assertEqual(Organization.objects.get().pk, self.second.pk)
        deed.refresh_from_db()
        initiative.refresh_from_db()
        self.assertEqual(deed.organization, self.second)
        self.assertEqual(initiative.organization, self.second)
        self.assertTrue(
            LogEntry.objects.filter(object_id=str(self.first.pk), action_flag=3).exists()
        )
        self.assertTrue(
            LogEntry.objects.filter(object_id=str(self.second.pk), action_flag=2).exists()
        )

    def test_merge_moves_everything_to_the_chosen_one(self):
        deed = DeedFactory.create(organization=self.second)

        self.post([self.first, self.second], post='yes', target=str(self.first.pk))

        self.assertEqual(Organization.objects.get().pk, self.first.pk)
        deed.refresh_from_db()
        self.assertEqual(deed.organization, self.first)
        self.first.refresh_from_db()
        self.assertEqual(self.first.website, 'https://samen.nl')
        self.assertTrue(self.first.verified)

    def test_merge_without_target(self):
        response = self.post([self.first, self.second], post='yes')

        self.assertContains(response, 'Select the item to merge into')
        self.assertEqual(Organization.objects.count(), 2)

    def test_merge_two_connect_organizations(self):
        kept = ActorFactory.create(origin=self.first)
        merged = ActorFactory.create(origin=self.second)
        site_settings = SitePlatformSettings.load()
        site_settings.organization = self.first
        site_settings.save()

        self.post([self.first, self.second], post='yes', target=str(self.first.pk))

        self.assertEqual(Organization.objects.get().pk, self.first.pk)
        kept.refresh_from_db()
        self.assertEqual(kept.origin, self.first)
        tombstone = Tombstone.objects.get(pk=merged.pk)
        self.assertEqual(tombstone.also_known_as, kept.pub_url)
        self.assertEqual(Move.objects.get(object=tombstone).target, kept)

    def test_merge_connect_organization_moves_actor(self):
        actor = ActorFactory.create(origin=self.second)

        self.post([self.first, self.second], post='yes', target=str(self.first.pk))

        self.assertEqual(Organization.objects.get().pk, self.first.pk)
        actor.refresh_from_db()
        self.assertEqual(actor.origin, self.first)

    def test_needs_permission(self):
        self.client.force_login(BlueBottleUserFactory.create(is_staff=True))

        response = self.post([self.first, self.second], post='yes', target=str(self.first.pk))

        self.assertEqual(Organization.objects.count(), 2)
        self.assertEqual(response.status_code, 403)
