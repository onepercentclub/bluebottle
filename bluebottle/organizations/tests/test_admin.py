from io import BytesIO

from django.core.files import File
from django.urls import reverse

from bluebottle.activity_pub.models import Follow, Following
from bluebottle.activity_pub.tests.factories import (
    OrganizationFactory as ActivityPubOrganizationFactory
)
from bluebottle.activity_pub.utils import get_platform_actor
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.organizations.models import Organization
from bluebottle.test.factory_models.organizations import OrganizationFactory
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
        self.ap_organization = ActivityPubOrganizationFactory.create(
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
