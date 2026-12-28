from django.contrib.admin.sites import AdminSite
from django.test import RequestFactory

from bluebottle.activity_pub.tests.factories import GoodDeedFactory
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.deeds.admin import DeedAdmin
from bluebottle.deeds.tests.factories import DeedFactory
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory

from bluebottle.initiatives.tests.factories import InitiativeFactory

from bluebottle.deeds.models import Deed
from bluebottle.initiatives.models import InitiativePlatformSettings
from django.urls import reverse

from bluebottle.test.utils import BluebottleAdminTestCase

NEXT_STEP_FIELDS = [
    'next_step_info', 'next_step_title', 'next_step_description',
    'next_step_button_label', 'next_step_link',
]


class DeedAdminTestCase(BluebottleAdminTestCase):

    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)
        self.initiative = InitiativeFactory.create(status='approved')
        self.owner = BlueBottleUserFactory.create()

        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()

        self.request = RequestFactory().get('/')
        self.request.user = self.superuser
        self.deed_admin = DeedAdmin(Deed, AdminSite())

    def test_admin_deeds_feature_flag(self):
        initiative_settings = InitiativePlatformSettings.load()
        initiative_settings.activity_types = ['funding', 'dateactivity', 'periodactivity']
        initiative_settings.save()
        url = reverse('admin:index')
        page = self.app.get(url)
        self.assertFalse('Deeds' in page.text)

        initiative_settings.activity_types = ['deed', 'funding', 'dateactivity', 'periodactivity']
        initiative_settings.save()
        url = reverse('admin:index')
        page = self.app.get(url)
        self.assertTrue('Deeds' in page.text)

    def test_admin_create_deed(self):
        url = reverse('admin:deeds_deed_changelist')
        page = self.app.get(url)
        page = page.click('Add Deed')
        form = page.forms['deed_form']
        form['title'] = 'A small step'
        form['initiative'] = self.initiative.id
        form['owner'] = self.owner.id
        form.submit()
        self.assertEqual(Deed.objects.count(), 1)

    def test_registration_fields_local(self):
        deed = DeedFactory.create()
        fields = self.deed_admin.get_registration_fields(self.request, deed)

        for field in NEXT_STEP_FIELDS:
            self.assertIn(field, fields)

        self.assertNotIn('review_info_box', fields)

    def test_registration_fields_without_obj(self):
        fields = self.deed_admin.get_registration_fields(self.request, None)

        for field in NEXT_STEP_FIELDS:
            self.assertIn(field, fields)

        self.assertNotIn('review_info_box', fields)

    def test_registration_fields_adopted(self):
        deed = DeedFactory.create()
        GoodDeedFactory.create(adopted=deed)

        fields = self.deed_admin.get_registration_fields(self.request, deed)

        for field in NEXT_STEP_FIELDS:
            self.assertNotIn(field, fields)

        self.assertEqual(
            fields, ('start', 'end', 'target', 'send_thank_you_message', 'review_info_box')
        )

    def test_registration_fields_supplier(self):
        deed = DeedFactory.create()
        GoodDeedFactory.create(origin=deed)

        fields = self.deed_admin.get_registration_fields(self.request, deed)

        for field in NEXT_STEP_FIELDS:
            self.assertNotIn(field, fields)

        self.assertEqual(
            fields, ('start', 'end', 'target', 'send_thank_you_message', 'review_info_box')
        )

    def test_review_info_box(self):
        deed = DeedFactory.create()
        self.assertIn(
            'Review actions are disabled for synced activities',
            self.deed_admin.review_info_box(deed)
        )

    def test_readonly_fields_local(self):
        deed = DeedFactory.create()
        readonly_fields = self.deed_admin.get_readonly_fields(self.request, deed)

        self.assertIn('review_info_box', readonly_fields)
        for field in ['next_step_title', 'next_step_description', 'next_step_button_label', 'next_step_link']:
            self.assertNotIn(field, readonly_fields)

    def test_readonly_fields_adopted(self):
        deed = DeedFactory.create()
        GoodDeedFactory.create(adopted=deed)

        readonly_fields = self.deed_admin.get_readonly_fields(self.request, deed)

        for field in [
            'title', 'description_preview', 'image', 'video_url', 'slug',
            'next_step_title', 'next_step_description', 'next_step_button_label', 'next_step_link',
            'start', 'end', 'target', 'review_info_box',
        ]:
            self.assertIn(field, readonly_fields)

    def test_readonly_fields_supplier(self):
        deed = DeedFactory.create()
        GoodDeedFactory.create(origin=deed)

        readonly_fields = self.deed_admin.get_readonly_fields(self.request, deed)

        for field in [
            'next_step_title', 'next_step_description', 'next_step_button_label', 'next_step_link',
            'review_info_box',
        ]:
            self.assertIn(field, readonly_fields)

        for field in ['title', 'description_preview', 'start', 'end', 'target']:
            self.assertNotIn(field, readonly_fields)
