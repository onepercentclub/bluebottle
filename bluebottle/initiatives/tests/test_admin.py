# -*- coding: utf-8 -*-

import json
from builtins import str

from django.contrib.admin.sites import AdminSite
from django.contrib.messages import get_messages
from django.core import mail
from django.urls import reverse
from rest_framework import status
from rest_framework.status import HTTP_200_OK

from bluebottle.clients import properties
from bluebottle.deeds.tests.factories import DeedFactory
from bluebottle.files.tests.factories import ImageFactory
from bluebottle.initiatives.admin import InitiativeAdmin, ThemeAdmin
from bluebottle.initiatives.models import Initiative, Theme, InitiativePlatformSettings
from bluebottle.initiatives.tests.factories import InitiativeFactory, InitiativePlatformSettingsFactory
from bluebottle.organizations.models import Organization
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.organizations import OrganizationContactFactory, OrganizationFactory
from bluebottle.test.utils import BluebottleAdminTestCase
from bluebottle.time_based.tests.factories import DeadlineActivityFactory


class TestInitiativeAdmin(BluebottleAdminTestCase):

    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super(TestInitiativeAdmin, self).setUp()
        self.site = AdminSite()
        self.initiative_admin = InitiativeAdmin(Initiative, self.site)
        self.initiative = InitiativeFactory.create(
            title='The Dharma Initiative',
            reviewer=None
        )
        self.initiative.states.submit(save=True)

        self.approve_url = reverse(
            'admin:initiatives_initiative_state_transition',
            args=(self.initiative.id, 'states', 'approve')
        )

    def test_initiative_admin(self):
        image = ImageFactory.create()
        self.initiative.image = image
        self.initiative.save()
        self.client.force_login(self.superuser)
        admin_url = reverse('admin:initiatives_initiative_change',
                            args=(self.initiative.id,))
        response = self.client.get(admin_url)
        self.assertContains(response, image.id)
        self.assertContains(response, 'View on site')
        self.assertContains(response, 'class="viewsitelink" target="_blank"')
        self.assertContains(response, 'Activities')
        self.assertContains(response, 'Messages')
        self.assertContains(response, 'Impact location')

    def test_initiative_admin_wrong_id(self):
        image = ImageFactory.create()
        self.initiative.image = image
        self.initiative.save()
        self.client.force_login(self.superuser)
        admin_url = reverse('admin:initiatives_initiative_change',
                            args=(123456789,))
        response = self.client.get(admin_url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/en/admin/')
        messages = list(get_messages(response.wsgi_request))
        self.assertEqual(len(messages), 1)
        self.assertEqual(
            str(messages[0]),
            'Initiative with ID “123456789” can’t be found. '
            'Perhaps you don’t have permission to view it or maybe it was deleted?'
        )

    def test_initiative_admin_with_organization_contact(self):
        self.initiative.contact = OrganizationFactory.create()
        self.initiative.organization_contact = OrganizationContactFactory.create()
        self.initiative.has_organization = True
        self.initiative.save()
        self.assertIsNotNone(self.initiative.organization_contact)
        self.client.force_login(self.superuser)
        admin_url = reverse('admin:initiatives_initiative_change',
                            args=(self.initiative.id,))
        response = self.client.get(admin_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_review_initiative_send_mail(self):
        response = self.app.get(self.approve_url, user=self.superuser)
        mail.outbox = []

        # Should show confirmation page
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertContains(response, 'You are about to')
        self.assertContains(response, 'Send email notifications')

        # Confirm should change status
        response = self.app.post(self.approve_url, {
            'confirm': "Yes, I'm sure",
            'send_messages': 'on'
        }, user=self.superuser)
        self.assertEqual(response.status_code, status.HTTP_302_FOUND, 'Should redirect back to initiative change')
        self.initiative = Initiative.objects.get(pk=self.initiative.id)
        self.assertEqual(self.initiative.status, 'approved')
        # Should send out one mail
        self.assertEqual(len(mail.outbox), 1)

    def test_review_initiative_send_no_mail(self):
        mail.outbox = []
        response = self.app.get(self.approve_url, user=self.superuser)

        # Should show confirmation page
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertContains(response, 'You are about to')
        self.assertContains(response, 'Send email')

        # Confirm should change status
        response = self.app.post(self.approve_url, {
            'confirm': "Yes, I'm sure",
        }, user=self.superuser)
        self.assertEqual(response.status_code, status.HTTP_302_FOUND, 'Should redirect back to initiative change')
        self.initiative = Initiative.objects.get(pk=self.initiative.id)
        self.assertEqual(self.initiative.status, 'approved')
        # No mail should be sent
        self.assertEqual(len(mail.outbox), 0)

    def test_review_initiative_request_changes(self):
        request_changes_url = reverse(
            'admin:initiatives_initiative_state_transition',
            args=(self.initiative.id, 'states', 'request_changes')
        )

        self.client.force_login(self.superuser)
        response = self.app.get(request_changes_url, user=self.superuser)

        # Should show confirmation page
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertContains(response, 'You are about to')
        self.assertNotContains(response, 'Don\'t send any messages')

        # Confirm should change status
        response = self.app.post(self.approve_url, {
            'confirm': "Yes, I'm sure",
            'send_messages': 'on',
            'post': 'yes'
        }, user=self.superuser)
        self.assertEqual(response.status_code, status.HTTP_302_FOUND, 'Should redirect back to initiative change')
        self.initiative = Initiative.objects.get(pk=self.initiative.id)
        self.assertEqual(self.initiative.status, 'approved')

    def test_review_initiative_illegal_transition(self):
        self.client.force_login(self.superuser)
        # reject the
        self.initiative.states.reject(save=True)

        response = self.client.get(self.approve_url)
        self.assertEqual(response.status_code, 302, 'Should redirect back to initiative change')

        self.initiative = Initiative.objects.get(pk=self.initiative.id)
        self.assertEqual(self.initiative.status, 'rejected')
        messages = list(get_messages(response.wsgi_request))
        self.assertEqual(str(messages[0]), 'Transition not possible: Approve')

    def test_review_initiative_unauthorized(self):
        response = self.client.post(self.approve_url, {'confirm': False})
        # Should redirect with message
        self.assertEqual(response.status_code, status.HTTP_302_FOUND)
        self.assertTrue(response.url.startswith('/en/admin/login'))
        self.initiative = Initiative.objects.get(pk=self.initiative.id)
        self.assertEqual(self.initiative.status, 'submitted')

    def test_review_initiative_no_permission(self):
        self.client.force_login(BlueBottleUserFactory.create(is_staff=True))

        response = self.client.post(self.approve_url, {'confirm': False})
        # Should redirect with message
        self.assertEqual(response.status_code, status.HTTP_302_FOUND)
        self.initiative = Initiative.objects.get(pk=self.initiative.id)
        self.assertEqual(self.initiative.status, 'submitted')

    def test_hide_delete_transition(self):
        initiative = InitiativeFactory.create()
        self.client.force_login(self.superuser)
        admin_url = reverse('admin:initiatives_initiative_change', args=(initiative.pk,))

        response = self.client.get(admin_url)
        self.assertFalse(
            '/en/admin/initiatives/initiative/{}/transition/states/delete'.format(
                initiative.pk
            ) in response.content.decode('utf-8')
        )

    def test_add_reviewer(self):
        self.app.set_user(self.staff_member)
        reviewer = BlueBottleUserFactory.create()
        admin_url = reverse('admin:initiatives_initiative_change', args=(self.initiative.id,))
        mail.outbox = []
        page = self.app.get(admin_url)
        form = page.forms['initiative_form']
        form.set('reviewer', reviewer.id)
        page = form.submit()
        self.assertTrue('<h3>Send email</h3>' in page.text)
        form = page.forms[1]
        form.submit()

        # Should send out one mail that contains admin url and contact email
        self.assertEqual(len(mail.outbox), 1)
        admin_url = '/admin/initiatives/initiative/{}/change'.format(self.initiative.id)
        self.assertTrue(admin_url in mail.outbox[0].body)
        self.assertTrue('contact@my-bluebottle-project.com' in mail.outbox[0].body)
        self.initiative.refresh_from_db()
        self.assertEqual(self.initiative.reviewer, reviewer)

    def test_invalid_form_shows_errors(self):
        self.app.set_user(self.staff_member)
        admin_url = reverse('admin:initiatives_initiative_change', args=(self.initiative.id,))
        page = self.app.get(admin_url)
        form = page.forms['initiative_form']
        form['owner'].force_value('999999')

        page = form.submit()

        self.assertEqual(page.status, '200 OK')
        self.assertTrue('Select a valid choice' in page.text)

    def test_add_reviewer_cancel(self):
        self.app.set_user(self.staff_member)
        reviewer = BlueBottleUserFactory.create()
        admin_url = reverse('admin:initiatives_initiative_change', args=(self.initiative.id,))
        mail.outbox = []
        page = self.app.get(admin_url)
        form = page.forms['initiative_form']
        form.set('reviewer', reviewer.id)
        page = form.submit()
        self.assertTrue('<h3>Send email</h3>' in page.text)
        page.click('No, take me back')

        self.assertEqual(len(mail.outbox), 0)
        self.initiative.refresh_from_db()
        self.assertNotEqual(self.initiative.reviewer, reviewer)

    def test_add_reviewer_without_title(self):
        initiative = InitiativeFactory.create(title='')
        self.app.set_user(self.staff_member)
        reviewer = BlueBottleUserFactory.create()
        admin_url = reverse('admin:initiatives_initiative_change', args=(initiative.id,))
        mail.outbox = []
        page = self.app.get(admin_url)
        form = page.forms['initiative_form']
        form.set('reviewer', reviewer.id)
        page = form.submit()
        self.assertTrue('<h3>Send email</h3>' in page.text)
        page.click('No, take me back')

        self.assertEqual(len(mail.outbox), 0)
        self.initiative.refresh_from_db()
        self.assertNotEqual(initiative.reviewer, reviewer)

    def test_admin_open_initiative_disabled(self):
        initiative = InitiativeFactory.create()
        url = reverse('admin:initiatives_initiative_change', args=(initiative.id,))
        self.app.set_user(self.staff_member)
        page = self.app.get(url)
        self.assertFalse('is_open' in page.forms[1].fields)

    def test_admin_open_initiative_enabled(self):
        InitiativePlatformSettingsFactory.create(
            enable_open_initiatives=True
        )
        initiative = InitiativeFactory.create()
        url = reverse('admin:initiatives_initiative_change', args=(initiative.id,))
        self.app.set_user(self.staff_member)
        page = self.app.get(url)
        self.assertTrue('is_open' in page.forms[1].fields)

    def test_paginated_activities(self):
        small_initiative = InitiativeFactory.create(title='Small initiative')
        DeadlineActivityFactory.create_batch(3, initiative=small_initiative)

        self.app.set_user(self.staff_member)
        small_url = reverse('admin:initiatives_initiative_change', args=(small_initiative.id,))
        page = self.app.get(small_url)
        self.assertNotContains(page, 'btn-page page-selected')
        self.assertNotContains(page, 'btn-page results')

        DeadlineActivityFactory.create_batch(11, initiative=self.initiative)
        admin_url = reverse('admin:initiatives_initiative_change', args=(self.initiative.id,))
        page = self.app.get(admin_url)
        self.assertContains(page, '<span class="btn-page page-selected">1</span>')
        self.assertContains(page, '11 results')

        page = self.app.get(f'{admin_url}?page=2')
        self.assertContains(page, '<span class="btn-page page-selected">2</span>')
        self.assertContains(page, 'previous')


class TestThemeAdmin(BluebottleAdminTestCase):

    def setUp(self):
        super(TestThemeAdmin, self).setUp()
        self.site = AdminSite()
        self.skill_admin = ThemeAdmin(Theme, self.site)
        self.client.force_login(self.superuser)
        InitiativeFactory.create()

    def test_theme_admin_list(self):
        url = reverse('admin:initiatives_theme_changelist')
        response = self.client.get(url)
        self.assertTrue(response, HTTP_200_OK)

    def test_theme_admin_staf(self):
        url = reverse('admin:initiatives_theme_changelist')
        response = self.app.get(url, user=self.staff_member)
        self.assertEqual(response.status, '200 OK')


class TestInitiativePlatformSettingsAdmin(BluebottleAdminTestCase):

    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super(TestInitiativePlatformSettingsAdmin, self).setUp()
        self.initiative_settings = InitiativePlatformSettings.load()
        self.initiative_settings.initiative_search_filters = ['theme']
        self.initiative_settings.activity_search_filters = ['theme']
        self.initiative_settings.save()

    def test_admin_open_initiative_disabled(self):
        self.assertFalse(self.initiative_settings.enable_open_initiatives)
        url = reverse('admin:initiatives_initiativeplatformsettings_changelist')
        self.app.set_user(self.superuser)
        page = self.app.get(url)
        form = page.forms[1]
        self.assertFalse(form['enable_open_initiatives'].checked)
        form['enable_open_initiatives'].checked = True
        page = form.submit().follow()
        self.assertFalse('error' in page.text)
        self.assertEqual(page.status, '200 OK')
        self.initiative_settings.refresh_from_db()
        self.assertTrue(self.initiative_settings.enable_open_initiatives)

    def test_admin_team_activities(self):
        self.assertFalse(self.initiative_settings.team_activities)
        url = reverse('admin:initiatives_initiativeplatformsettings_change')
        self.app.set_user(self.superuser)
        page = self.app.get(url)
        form = page.forms[1]
        self.assertFalse(form['team_activities'].checked)
        form['team_activities'].checked = True
        page = form.submit().follow()
        self.assertEqual(page.status, '200 OK')
        self.assertFalse('error' in page.text)
        self.initiative_settings.refresh_from_db()
        self.assertTrue(self.initiative_settings.team_activities)


class TestInitiativeReviewerFilter(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super(TestInitiativeReviewerFilter, self).setUp()
        self.client.force_login(self.superuser)
        self.changelist_url = reverse('admin:initiatives_initiative_changelist')

        self.reviewer = BlueBottleUserFactory.create(is_staff=True)
        self.reviewed = InitiativeFactory.create(reviewer=self.reviewer)
        self.unreviewed = InitiativeFactory.create(reviewer=None)

    def test_invalid_reviewer_value_does_not_crash(self):
        for value in ('True', 'not-a-number', '1.5'):
            response = self.client.get(self.changelist_url, {'reviewer': value})

            self.assertIn(
                response.status_code,
                (status.HTTP_200_OK, status.HTTP_302_FOUND),
                'reviewer={} returned {}'.format(value, response.status_code),
            )

    def test_empty_reviewer_value_returns_changelist(self):
        response = self.client.get(self.changelist_url, {'reviewer': ''})

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_unknown_reviewer_id_returns_empty_changelist(self):
        response = self.client.get(self.changelist_url, {'reviewer': '999999'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.context['cl'].queryset.count(), 0)

    def test_valid_reviewer_id_still_filters(self):
        response = self.client.get(
            self.changelist_url, {'reviewer': str(self.reviewer.pk)}
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            list(response.context['cl'].queryset), [self.reviewed]
        )

    def test_me_still_filters_on_the_current_user(self):
        self.reviewed.reviewer = self.superuser
        self.reviewed.save()

        response = self.client.get(self.changelist_url, {'reviewer': 'me'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            list(response.context['cl'].queryset), [self.reviewed]
        )


class TestMyReviewingInitiativesDashboard(BluebottleAdminTestCase):
    """The dashboard module is what produced the bad ?reviewer=True URL."""

    def test_title_url_uses_a_value_the_filter_accepts(self):
        from bluebottle.initiatives.dashboard import MyReviewingInitiatives

        module = MyReviewingInitiatives()
        module.init_with_context(None)

        self.assertTrue(module.title_url.endswith('?reviewer=me'))


class TestMigrateToOrganization(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.owner = BlueBottleUserFactory.create()
        self.initiative = InitiativeFactory.create(
            title='Dharma Initiative',
            pitch='Making the island better',
            story=json.dumps({'html': '<p>We study the island</p>', 'delta': ''}),
            owner=self.owner,
            status='approved',
        )
        self.deed = DeedFactory.create(initiative=self.initiative, status='open')
        self.other_initiative = InitiativeFactory.create(title='Other Initiative')
        self.other_deed = DeedFactory.create(initiative=self.other_initiative)
        self.url = reverse(
            'admin:initiatives_initiative_migrate_to_organization', args=(self.initiative.pk,)
        )
        self.changelist_url = reverse('admin:initiatives_initiative_changelist')
        self.app.set_user(self.superuser)

    def test_link_on_detail(self):
        page = self.app.get(
            reverse('admin:initiatives_initiative_change', args=(self.initiative.pk,))
        )
        self.assertIn('Migrate to organisation', page.text)
        self.assertIn(self.url, page.text)

    def test_info_box_when_migrated(self):
        self.app.get(self.url).forms[1].submit('confirm')

        page = self.app.get(
            reverse('admin:initiatives_initiative_change', args=(self.initiative.pk,))
        )
        self.assertIn('This initiative was migrated to the organisation Dharma Initiative', page.text)

    def test_migrated_flag_can_be_reset(self):
        self.app.get(self.url).forms[1].submit('confirm')
        url = reverse('admin:initiatives_initiative_change', args=(self.initiative.pk,))

        form = self.app.get(url).forms['initiative_form']
        form['migrated_to_organization'] = False
        form.submit()

        self.initiative.refresh_from_db()
        self.assertFalse(self.initiative.migrated_to_organization)
        self.assertIsNotNone(self.initiative.organization)

    def test_no_info_box_when_not_migrated(self):
        page = self.app.get(
            reverse('admin:initiatives_initiative_change', args=(self.initiative.pk,))
        )
        self.assertNotIn('This initiative was migrated', page.text)

    def test_no_link_when_adding(self):
        page = self.app.get(reverse('admin:initiatives_initiative_add'))
        self.assertNotIn('Migrate to organisation', page.text)

    def test_migrate_creates_organization(self):
        page = self.app.get(self.url)
        self.assertIn('Dharma Initiative', page.text)
        response = page.forms[1].submit('confirm').follow(
            extra_environ={'wsgi.url_scheme': 'https'}
        )

        self.initiative.refresh_from_db()
        organization = self.initiative.organization
        self.assertEqual(organization.name, 'Dharma Initiative')
        self.assertEqual(organization.owner, self.owner)
        self.assertTrue(self.initiative.has_organization)
        messages = [str(message) for message in response.context['messages']]
        self.assertEqual(
            messages, ['The initiative was migrated to the organisation Dharma Initiative.']
        )

    def test_migrate_marks_initiative_as_migrated(self):
        self.assertFalse(self.initiative.migrated_to_organization)

        self.app.get(self.url).forms[1].submit('confirm')

        self.initiative.refresh_from_db()
        self.assertTrue(self.initiative.migrated_to_organization)

    def test_migrate_copies_pitch_and_story_in_base_language(self):
        self.app.get(self.url).forms[1].submit('confirm')

        self.initiative.refresh_from_db()
        organization = Organization.objects.get(pk=self.initiative.organization.pk)
        organization.set_current_language(properties.LANGUAGE_CODE)
        self.assertEqual(organization.slogan, 'Making the island better')
        self.assertIn('We study the island', organization.story.html)
        self.assertEqual(
            list(organization.get_available_languages()), [properties.LANGUAGE_CODE]
        )

    def test_migrate_truncates_long_pitch(self):
        self.initiative.pitch = 'x' * 350
        self.initiative.save()

        self.app.get(self.url).forms[1].submit('confirm')

        self.initiative.refresh_from_db()
        self.assertEqual(len(self.initiative.organization.slogan), 255)

    def test_migrate_moves_activities(self):
        title = self.deed.title
        self.app.get(self.url).forms[1].submit('confirm')

        self.initiative.refresh_from_db()
        self.deed.refresh_from_db()
        self.other_deed.refresh_from_db()
        self.assertEqual(self.deed.organization, self.initiative.organization)
        self.assertEqual(self.deed.status, 'open')
        self.assertEqual(self.deed.title, title)
        self.assertNotEqual(self.other_deed.organization, self.deed.organization)

    def test_migrate_twice_does_not_create_a_second_organization(self):
        self.app.get(self.url).forms[1].submit('confirm')
        self.app.get(self.url).forms[1].submit('confirm')

        self.assertEqual(Organization.objects.filter(name='Dharma Initiative').count(), 1)

    def test_migrate_overwrites_partner_organization_of_activity(self):
        self.deed.organization = OrganizationFactory.create()
        self.deed.save()

        self.app.get(self.url).forms[1].submit('confirm')

        self.initiative.refresh_from_db()
        self.deed.refresh_from_db()
        self.assertEqual(self.deed.organization, self.initiative.organization)

    def test_migrate_without_confirm_changes_nothing(self):
        self.app.get(self.url)

        self.initiative.refresh_from_db()
        self.assertIsNone(self.initiative.organization)

    def test_migrate_without_permission(self):
        self.app.set_user(BlueBottleUserFactory.create(is_staff=True))
        response = self.app.post(
            self.url, {'confirm': 'Confirm'}, expect_errors=True
        )

        self.assertNotEqual(response.status_code, 200)
        self.initiative.refresh_from_db()
        self.assertIsNone(self.initiative.organization)

    def bulk_action(self, initiatives):
        page = self.app.get(self.changelist_url)
        form = page.forms['changelist-form']
        form['action'] = 'migrate_to_organization'
        form['_selected_action'] = [str(initiative.pk) for initiative in initiatives]
        page = form.submit()
        self.assertIn('Migrate to organisation', page.text)

        return page.forms[1].submit('confirm').follow(
            extra_environ={'wsgi.url_scheme': 'https'}
        )

    def test_bulk_action_asks_for_confirmation(self):
        page = self.app.get(self.changelist_url)
        form = page.forms['changelist-form']
        form['action'] = 'migrate_to_organization'
        form['_selected_action'] = [str(self.initiative.pk)]
        page = form.submit()

        self.assertIn('Dharma Initiative', page.text)
        self.assertNotIn('Other Initiative', page.text)
        self.initiative.refresh_from_db()
        self.assertIsNone(self.initiative.organization)

    def test_bulk_action_creates_organizations(self):
        response = self.bulk_action([self.initiative, self.other_initiative])

        self.initiative.refresh_from_db()
        self.other_initiative.refresh_from_db()
        self.assertEqual(self.initiative.organization.name, 'Dharma Initiative')
        self.assertEqual(self.other_initiative.organization.name, 'Other Initiative')
        self.assertNotEqual(self.initiative.organization, self.other_initiative.organization)
        messages = [str(message) for message in response.context['messages']]
        self.assertEqual(messages, ['2 initiatives migrated to an organisation.'])
