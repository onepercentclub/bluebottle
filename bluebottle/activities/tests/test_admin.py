import json
from django.urls import reverse

from bluebottle.activity_pub.tests.factories import CreateFactory, DoGoodEventFactory, OrganizationFactory
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.deeds.tests.factories import DeedFactory
from bluebottle.offices.tests.factories import LocationFactory
from bluebottle.test.utils import BluebottleAdminTestCase
from bluebottle.time_based.models import DateActivity
from bluebottle.time_based.tests.factories import DateActivityFactory


class DateActivityAdminTestCase(BluebottleAdminTestCase):

    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)

    def test_admin_submit_when_complete(self):
        activity = DateActivityFactory.create(title='')
        url = reverse('admin:time_based_dateactivity_change', args=(activity.id,))

        page = self.app.get(url)

        form = page.forms['dateactivity_form']
        form['title'] = 'Complete activity'
        form['description'] = json.dumps({'html': 'Description', 'delta': ''})
        form.submit()

        activity.refresh_from_db()

        self.assertEqual(activity.status, 'submitted')

    def test_admin_approve_when_complete(self):
        activity = DateActivityFactory.create(title='')

        activity.initiative.states.submit()
        activity.initiative.states.approve(save=True)

        url = reverse('admin:time_based_dateactivity_change', args=(activity.id,))

        page = self.app.get(url)

        form = page.forms['dateactivity_form']
        form['title'] = 'Complete activity'
        form['description'] = json.dumps({'html': 'Description', 'delta': ''})

        page = form.submit()
        page.forms[1].submit()

        activity.refresh_from_db()
        self.assertEqual(activity.title, 'Complete activity')
        self.assertEqual(activity.status, 'draft')

    def test_admin_save_keeps_reopened_activity_in_draft(self):
        activity = DateActivityFactory.create()
        activity.initiative.states.submit()
        activity.initiative.states.approve(save=True)
        DateActivity.objects.filter(pk=activity.pk).update(status='expired')
        activity.refresh_from_db()
        activity.states.reopen_manually(save=True)
        self.assertEqual(activity.status, 'draft')

        url = reverse('admin:time_based_dateactivity_change', args=(activity.id,))
        form = self.app.get(url).forms['dateactivity_form']
        form['title'] = 'Reopened activity'
        form['description'] = json.dumps({'html': 'Description', 'delta': ''})
        page = form.submit()
        page.forms[1].submit()

        activity.refresh_from_db()
        self.assertEqual(activity.title, 'Reopened activity')
        self.assertEqual(activity.status, 'draft')

    def test_admin_deed_not_submit_when_complete(self):
        activity = DeedFactory.create()
        activity.initiative.states.submit()
        activity.initiative.states.approve(save=True)

        url = reverse('admin:deeds_deed_change', args=(activity.id,))
        form = self.app.get(url).forms['deed_form']
        form['title'] = 'Complete deed'
        form['description'] = json.dumps({'html': 'Description', 'delta': ''})
        page = form.submit()
        self.assertEqual(page.status_int, 302)

        activity.refresh_from_db()
        self.assertEqual(activity.title, 'Complete deed')
        self.assertEqual(activity.status, 'draft')

    def test_admin_not_submit_when_incomplete(self):
        activity = DateActivityFactory.create(title='', description='')
        url = reverse('admin:time_based_dateactivity_change', args=(activity.id,))

        page = self.app.get(url)

        form = page.forms['dateactivity_form']
        form['title'] = 'Complete activity'
        page = form.submit()

        activity.refresh_from_db()

        self.assertEqual(activity.status, 'draft')

    def test_admin_office_location(self):
        LocationFactory.create()
        activity = DateActivityFactory.create()
        url = reverse('admin:time_based_dateactivity_change', args=(activity.id,))

        page = self.app.get(url)
        form = page.forms['dateactivity_form']
        self.assertTrue('office_location' in form.fields)


class ActivityAdminPartnerTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.superuser)

        self.url = reverse('admin:activities_activity_changelist')

    def test_partner_filter_and_column_when_consumer(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['consumer']
        site_settings.save()

        partner = OrganizationFactory.create(name='DLL Partner')
        activity = DateActivityFactory.create()
        event = DoGoodEventFactory.create(adopted=activity)
        CreateFactory.create(actor=partner, object=event)

        page = self.app.get(self.url)
        self.assertIn('Partner', page.text)
        self.assertIn('DLL Partner', page.text)

        filtered = self.app.get(f'{self.url}?partner={partner.pk}')
        self.assertIn(activity.title, filtered.text)

    def test_partner_filter_hidden_when_not_consumer(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier']
        site_settings.save()

        page = self.app.get(self.url)
        self.assertNotIn('?partner=', page.text)
        filters = page.html.find(id='changelist-filter')
        if filters:
            self.assertNotIn('Partner', filters.text)


class PolymorphicParentAdminInvalidIdTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.superuser)
        self.url = reverse('admin:activities_activity_changelist')

    def test_contribution_change_non_numeric_id(self):
        for object_id in ['foo', 'https://example.com/en/admin/time_based/dateactivity/6134']:
            url = reverse('admin:activities_contribution_change', args=(object_id,))
            self.app.get(url, status=404)

    def test_activity_change_non_numeric_id(self):
        url = reverse('admin:activities_activity_change', args=('foo',))
        self.app.get(url, status=404)

    def test_delete_and_history_non_numeric_id(self):
        for model in ['contribution', 'activity']:
            for view in ['delete', 'history']:
                url = reverse(f'admin:activities_{model}_{view}', args=('foo',))
                self.app.get(url, status=404)

    def test_activity_change_redirects_to_child_admin(self):
        activity = DateActivityFactory.create()
        url = reverse('admin:activities_activity_change', args=(activity.id,))
        page = self.app.get(url)
        self.assertIn('dateactivity_form', page.forms)
