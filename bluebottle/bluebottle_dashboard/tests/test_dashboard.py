# coding=utf-8
from django.test.client import RequestFactory
from django.urls import reverse
from jet.dashboard.dashboard import DefaultAppIndexDashboard

from bluebottle.bluebottle_dashboard.dashboard import CustomAppIndexDashboard
from bluebottle.bluebottle_dashboard.tests.factories import UserDashboardModuleFactory
from bluebottle.bluebottle_dashboard.utils import get_menu_items
from bluebottle.initiatives.models import InitiativePlatformSettings
from bluebottle.members.models import MemberPlatformSettings
from bluebottle.offices.tests.factories import LocationFactory
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.utils import BluebottleAdminTestCase, ApiClient


class MainDashboardTestCase(BluebottleAdminTestCase):
    """
    Test main admin dashboard
    """

    def setUp(self):
        super(MainDashboardTestCase, self).setUp()
        self.init_projects()
        self.client.force_login(self.superuser)
        self.admin_url = reverse('admin:index')

    def test_main_dashboard(self):
        self.superuser.location = LocationFactory.create()
        self.superuser.save()
        response = self.client.get(self.admin_url)
        self.assertContains(response, 'Recently joined users')
        self.assertContains(response, 'Recently submitted initiatives')


class RecentActionsDashboardTestCase(BluebottleAdminTestCase):
    """
    Recent actions are only shown to superusers and the Staff group
    """

    def setUp(self):
        super().setUp()
        self.other_staff = BlueBottleUserFactory.create(is_staff=True)
        self.admin_url = reverse('admin:index')

    def test_superuser(self):
        self.client.force_login(self.superuser)
        self.assertContains(self.client.get(self.admin_url), 'Recent Actions')

    def test_staff_group(self):
        self.client.force_login(self.staff_member)
        self.assertContains(self.client.get(self.admin_url), 'Recent Actions')

    def test_other_staff(self):
        self.client.force_login(self.other_staff)
        self.assertNotContains(self.client.get(self.admin_url), 'Recent Actions')


class CustomAppDashboardTestCase(BluebottleAdminTestCase):
    """
    Test custom app dashboard loading
    """

    def setUp(self):
        super(CustomAppDashboardTestCase, self).setUp()
        self.client.force_login(self.superuser)
        self.admin_url = reverse('admin:index')
        self.request = RequestFactory().get(self.admin_url)
        self.request.user = self.superuser

    def test_non_existing_app_dashboard(self):
        dash = CustomAppIndexDashboard({'request': self.request}, app_label='orders')
        self.assertTrue(isinstance(dash, DefaultAppIndexDashboard))


class DashboardWidgetTestCase(BluebottleAdminTestCase):

    def setUp(self):
        super(DashboardWidgetTestCase, self).setUp()
        self.dashboard = UserDashboardModuleFactory.create(
            title='Links',
            user=self.superuser,
            module='jet.dashboard.modules.LinkList'
        )
        self.widget_admin_url = reverse('jet-dashboard:update_module', args=(self.dashboard.id,))

        self.client = ApiClient(self.__class__.tenant, enforce_csrf_checks=True)
        self.client.force_login(self.superuser)

    def test_changing_widget_title_without_csrf(self):
        data = {
            'csrfmiddlewaretoken': 'invalid',
            'title': 'You have been owned!',
            'layout': 'stacked',
            'children-TOTAL_FORMS': 0,
            'children-INITIAL_FORMS': 0,
            '_save': 'Save'
        }

        response = self.client.post(self.widget_admin_url, data, format='multipart')
        self.assertEqual(response.status_code, 403)
        self.dashboard.refresh_from_db()
        self.assertEqual(self.dashboard.title, 'Links')

    def test_changing_widget_title_with_csrf(self):
        response = self.client.get(self.widget_admin_url)
        csrf = self.get_csrf_token(response)
        data = {
            'csrfmiddlewaretoken': csrf,
            'title': 'Nice Links',
            'layout': 'stacked',
            'children-TOTAL_FORMS': 0,
            'children-INITIAL_FORMS': 0,
            '_save': 'Save'
        }
        response = self.client.post(self.widget_admin_url, data, format='multipart')
        self.assertEqual(response.status_code, 302)
        self.dashboard.refresh_from_db()
        self.assertEqual(self.dashboard.title, 'Nice Links')


class AdminMenuTestCase(BluebottleAdminTestCase):
    """
    Test main admin menu
    """

    def setUp(self):
        super(AdminMenuTestCase, self).setUp()
        self.client.force_login(self.superuser)
        self.admin_url = reverse('admin:index')

    def test_main_menu_options_disabled(self):
        response = self.client.get(self.admin_url)
        self.assertNotContains(response, 'Work location groups')
        self.assertNotContains(response, 'Impact types')
        self.assertNotContains(response, 'Segment types')

    def test_main_menu_options_enabled(self):
        member_settings = MemberPlatformSettings.load()
        member_settings.enable_segments = True
        member_settings.save()

        initiative_settings = InitiativePlatformSettings.load()
        initiative_settings.enable_impact = True
        initiative_settings.enable_office_regions = True
        initiative_settings.save()

        response = self.client.get(self.admin_url)
        self.assertContains(response, 'Work location groups')
        self.assertContains(response, 'Impact types')
        self.assertContains(response, 'All segment types')

    def test_staff_member_sees_initiatives_and_activity_menu(self):
        self.assertFalse(self.staff_member.is_superuser)
        self.assertTrue(self.staff_member.has_perm('activities.change_activity'))

        request = RequestFactory().get(self.admin_url)
        request.user = self.staff_member
        menu_groups = get_menu_items({'user': self.staff_member, 'request': request})
        initiatives_menu = next(
            group for group in menu_groups if group['app_label'] == 'activities'
        )
        self.assertTrue(initiatives_menu['has_perms'])
        self.assertEqual(str(initiatives_menu['label']), 'Initiatives & Activities')

        self.client.force_login(self.staff_member)
        response = self.client.get(self.admin_url)
        self.assertContains(response, 'Initiatives & Activities', html=True)

    def test_organisations_have_own_menu_section(self):
        request = RequestFactory().get(self.admin_url)
        request.user = self.staff_member
        menu_groups = get_menu_items({'user': self.staff_member, 'request': request})

        organisations_menu = next(
            group for group in menu_groups if group['app_label'] == 'organizations'
        )
        self.assertTrue(organisations_menu['has_perms'])
        self.assertEqual(str(organisations_menu['label']), 'Organisations')
        self.assertEqual(
            [item['name'] for item in organisations_menu['items']],
            ['organization']
        )

        initiatives_menu = next(
            group for group in menu_groups if group['app_label'] == 'activities'
        )
        self.assertNotIn(
            'organization', [item['name'] for item in initiatives_menu['items']]
        )

    def test_organisations_menu_requires_permission(self):
        self.staff_member.groups.clear()
        request = RequestFactory().get(self.admin_url)
        request.user = self.staff_member
        menu_groups = get_menu_items({'user': self.staff_member, 'request': request})

        organisations_menu = next(
            group for group in menu_groups if group['app_label'] == 'organizations'
        )
        self.assertFalse(organisations_menu['has_perms'])

    def test_organisations_have_own_menu(self):
        request = RequestFactory().get(self.admin_url)
        request.user = self.staff_member
        menu_groups = get_menu_items({'user': self.staff_member, 'request': request})

        organisations_menu = next(
            group for group in menu_groups if group['label'] == 'Organisations'
        )
        self.assertEqual(
            [item['name'] for item in organisations_menu['items']],
            ['organization'],
        )

        activities_menu = next(
            group for group in menu_groups if group['app_label'] == 'activities'
        )
        self.assertNotIn(
            'organization',
            [item.get('name') for item in activities_menu['items']],
        )
