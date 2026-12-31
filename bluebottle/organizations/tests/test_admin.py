from bluebottle.activity_links.tests.factories import LinkedDeedFactory
from bluebottle.activity_pub.models import Accept
from bluebottle.activity_pub.tests.factories import FollowFactory
from bluebottle.activity_pub.tests.factories import OrganizationFactory as ActorFactory
from bluebottle.deeds.tests.factories import DeedFactory
from bluebottle.initiatives.tests.factories import InitiativeFactory
from bluebottle.organizations.models import Organization
from bluebottle.organizations.models import OrganizationMember
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.organizations import OrganizationFactory
from bluebottle.test.factory_models.organizations import (
    OrganizationMemberFactory
)
from bluebottle.test.utils import BluebottleAdminTestCase
from django.contrib.admin.models import LogEntry
from django.contrib.admin.sites import site
from django.urls import reverse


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
        link = page.html.find('a', {'class': 'viewsitelink'})
        self.assertTrue(link)
        self.assertEqual(link['target'], '_blank')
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


class OrganizationAdminConnectTabTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)
        self.admin = site._registry[Organization]
        self.local_actor = ActorFactory.create()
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
        organization = self.local_actor.organization
        page = self.page(organization)
        self.assertIn('field-connect_supplier', page.text)
        self.assertEqual(str(self.admin.connect_local_actor(organization)), 'Yes')
        self.assertEqual(str(self.admin.connect_supplier(organization)), 'No')
        self.assertEqual(str(self.admin.connect_consumer(organization)), 'No')

    def test_remote_partner_without_connection(self):
        organization = self.remote_actor.organization
        self.assertEqual(str(self.admin.connect_local_actor(organization)), 'No')
        self.assertEqual(str(self.admin.connect_supplier(organization)), 'No')
        self.assertEqual(str(self.admin.connect_consumer(organization)), 'No')

    def test_supplier(self):
        organization = self.remote_actor.organization
        follow = FollowFactory.create(actor=self.local_actor, object=self.remote_actor)
        self.assertEqual(
            str(self.admin.connect_supplier(organization)), 'Yes, waiting for acceptance'
        )
        Accept.objects.create(object=follow, actor=self.remote_actor, iri='https://partner.example/accept/1')
        self.assertEqual(str(self.admin.connect_supplier(organization)), 'Yes')
        self.assertEqual(str(self.admin.connect_consumer(organization)), 'No')
        self.assertIn('field-connect_supplier', self.page(organization).text)

    def test_consumer(self):
        organization = self.remote_actor.organization
        follow = FollowFactory.create(
            actor=self.remote_actor, object=self.local_actor, iri='https://partner.example/follow/1'
        )
        Accept.objects.create(object=follow, actor=self.local_actor)
        self.assertEqual(str(self.admin.connect_consumer(organization)), 'Yes')
        self.assertEqual(str(self.admin.connect_supplier(organization)), 'No')

    def test_shared_and_adopted_activities(self):
        organization = self.remote_actor.organization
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
                action='merge_organizations_action',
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

        self.assertContains(response, 'Pick the organisation you want to keep')
        self.assertEqual(Organization.objects.count(), 2)

    def test_refuses_two_connect_organizations(self):
        ActorFactory.create(organization=self.first)
        ActorFactory.create(organization=self.second)

        response = self.post([self.first, self.second], post='yes', target=str(self.first.pk))

        self.assertContains(response, 'can not be merged')
        self.assertEqual(Organization.objects.count(), 2)

    def test_connect_organization_has_to_be_kept(self):
        ActorFactory.create(organization=self.second)

        response = self.post([self.first, self.second], post='yes', target=str(self.first.pk))
        self.assertContains(response, 'Pick the organisation you want to keep')
        self.assertEqual(Organization.objects.count(), 2)

        self.post([self.first, self.second], post='yes', target=str(self.second.pk))
        self.assertEqual(Organization.objects.get().pk, self.second.pk)

    def test_needs_permission(self):
        self.client.force_login(BlueBottleUserFactory.create(is_staff=True))

        response = self.post([self.first, self.second], post='yes', target=str(self.first.pk))

        self.assertEqual(Organization.objects.count(), 2)
        self.assertEqual(response.status_code, 403)

    def test_list_activity_count(self):
        organization = OrganizationFactory.create(
            name='Dharma Initiative',
            website='http://dharma.in',
        )
        OrganizationFactory.create(name='Empty Org', website='http://empty.org')
        initiative = InitiativeFactory.create()
        DeedFactory.create_batch(2, initiative=initiative, organization=organization)

        page = self.app.get(reverse('admin:organizations_organization_changelist'))
        counts = {
            row.find('th').text.strip(): row.find('td', {'class': 'field-activity_count'}).text.strip()
            for row in page.html.select('#result_list tbody tr')
        }
        self.assertEqual(counts['Dharma Initiative'], '2')
        self.assertEqual(counts['Empty Org'], '0')
