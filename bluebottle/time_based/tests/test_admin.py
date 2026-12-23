import csv
import datetime
import json
from datetime import timedelta

from django.contrib.admin.sites import AdminSite
from django.contrib.gis.geos import Point
from django.core import mail
from django.test import RequestFactory
from django.urls import reverse
from django.utils.timezone import now

from bluebottle.bluebottle_dashboard.utils import get_menu_items
from bluebottle.files.tests.factories import PrivateDocumentFactory
from bluebottle.fsm.effects import TransitionEffect
from bluebottle.geo.models import Geolocation
from bluebottle.initiatives.tests.factories import InitiativeFactory
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.utils import BluebottleAdminTestCase, BluebottleTestCase
from bluebottle.time_based.admin import (
    DateActivityInterestAdminInline,
    ScheduleActivityAdmin,
    SkillAdmin,
    SlotInterestAdminInline,
    TeamAdmin,
    TeamScheduleSlotAdminInline,
)
from bluebottle.time_based.models import DateActivity, DateParticipant, ScheduleActivity, Skill, Team
from bluebottle.time_based.models import TimeContribution
from bluebottle.time_based.states import TimeContributionStateMachine
from bluebottle.time_based.tests.factories import (
    DateActivityFactory, DateActivitySlotFactory,
    DateParticipantFactory, DateRegistrationFactory,
    DeadlineActivityFactory,
    InterestFactory,
    RegisteredDateActivityFactory, RegisteredDateParticipantFactory,
    ScheduleActivityFactory, ScheduleRegistrationFactory,
    TeamFactory, TeamMemberFactory,
    TimeContributionFactory,
)
from bluebottle.time_based.triggers.contributions import should_succeed_instantly


class InterestAdminInlineTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)

    def test_activity_inline_shows_activity_and_slot_interests(self):
        activity = DateActivityFactory.create()
        activity_interest = InterestFactory.create(activity=activity, slot=None)
        slot = DateActivitySlotFactory.create(activity=activity)
        slot_interest = InterestFactory.create(activity=activity, slot=slot)

        url = reverse('admin:time_based_dateactivity_change', args=(activity.pk,))
        page = self.app.get(url)

        self.assertEqual(page.status_code, 200)
        self.assertIn('Interested members', page.text)
        self.assertIn(str(activity_interest.user), page.text)
        self.assertIn(str(slot_interest.user), page.text)

        inline = DateActivityInterestAdminInline(
            InterestFactory._meta.model, AdminSite()
        )
        request = RequestFactory().get('/')
        request.user = self.staff_member
        queryset = inline.get_queryset(request).filter(
            activity=activity
        )
        self.assertCountEqual(list(queryset), [activity_interest, slot_interest])

    def test_slot_inline_shows_slot_interests(self):
        activity = DateActivityFactory.create()
        slot = DateActivitySlotFactory.create(activity=activity)
        slot_interest = InterestFactory.create(activity=activity, slot=slot)
        InterestFactory.create(activity=activity, slot=None)

        url = reverse('admin:time_based_dateactivityslot_change', args=(slot.pk,))
        page = self.app.get(url)

        self.assertEqual(page.status_code, 200)
        self.assertIn('Interested members', page.text)
        self.assertIn(str(slot_interest.user), page.text)

        inline = SlotInterestAdminInline(InterestFactory._meta.model, AdminSite())
        request = RequestFactory().get('/')
        request.user = self.staff_member
        queryset = inline.get_queryset(request).filter(
            slot=slot
        )
        self.assertEqual(list(queryset), [slot_interest])

    def test_delete_interest_from_activity_inline(self):
        activity = DeadlineActivityFactory.create()
        interest = InterestFactory.create(activity=activity, slot=None)

        url = reverse('admin:time_based_deadlineactivity_change', args=(activity.pk,))
        page = self.app.get(url)
        form = page.forms['deadlineactivity_form']
        delete_field = next(
            name for name in form.fields if name.endswith('-DELETE')
            and name.startswith('interests-')
        )
        form[delete_field] = True
        page = form.submit()
        if 'confirm' in page.forms:
            page = page.forms['confirm'].submit()

        self.assertFalse(
            InterestFactory._meta.model.objects.filter(pk=interest.pk).exists()
        )

    def test_delete_slot_interest_from_date_activity_inline(self):
        activity = DateActivityFactory.create()
        slot = DateActivitySlotFactory.create(activity=activity)
        interest = InterestFactory.create(activity=activity, slot=slot)

        url = reverse('admin:time_based_dateactivity_change', args=(activity.pk,))
        page = self.app.get(url)
        form = page.forms['dateactivity_form']
        delete_field = next(
            name for name in form.fields if name.endswith('-DELETE')
            and name.startswith('interests-')
        )
        form[delete_field] = True
        page = form.submit()
        if 'confirm' in page.forms:
            page = page.forms['confirm'].submit()

        self.assertFalse(
            InterestFactory._meta.model.objects.filter(pk=interest.pk).exists()
        )

    def test_side_menu_shows_waiting_list(self):
        request = RequestFactory().get(reverse('admin:index'))
        request.user = self.superuser
        menu_groups = get_menu_items(
            {'user': self.superuser, 'request': request}
        )
        time_based = next(
            group for group in menu_groups if group['app_label'] == 'time_based'
        )
        labels = [str(item['label']) for item in time_based['items']]
        self.assertIn('Waiting list', labels)


class ScheduleActivityAdminRegistrationFieldsTest(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.request = RequestFactory().get('/')
        self.request.user = BlueBottleUserFactory.create(is_staff=True, is_superuser=True)
        self.schedule_admin = ScheduleActivityAdmin(ScheduleActivity, AdminSite())

    def test_registration_fields_without_registrations(self):
        activity = ScheduleActivityFactory.create()

        fields = self.schedule_admin.get_registration_fields(self.request, activity)

        self.assertNotIn('team_registration_warning', fields)

    def test_registration_fields_with_registrations(self):
        activity = ScheduleActivityFactory.create()
        ScheduleRegistrationFactory.create(activity=activity)

        fields = self.schedule_admin.get_registration_fields(self.request, activity)

        self.assertEqual(fields[0], 'team_registration_warning')
        self.assertIn('team_activity', fields)

    def test_registration_fields_include_team_participant_limit(self):
        activity = ScheduleActivityFactory.create(team_activity='teams')

        fields = self.schedule_admin.get_registration_fields(self.request, activity)

        self.assertIn('team_participant_limit', fields)

    def test_registration_fields_team_participant_limit_follows_capacity(self):
        activity = ScheduleActivityFactory.create(team_activity='teams')

        fields = list(self.schedule_admin.get_registration_fields(self.request, activity))

        self.assertEqual(fields.index('team_participant_limit'), fields.index('capacity') + 1)

    def test_registration_fields_exclude_team_participant_limit_for_individuals(self):
        activity = ScheduleActivityFactory.create(team_activity='individuals')

        fields = self.schedule_admin.get_registration_fields(self.request, activity)

        self.assertNotIn('team_participant_limit', fields)

    def test_registration_fields_include_team_participant_limit_when_adding(self):
        fields = self.schedule_admin.get_registration_fields(self.request, None)

        self.assertIn('team_participant_limit', fields)

    def test_get_fieldsets_includes_warning_when_registrations_exist(self):
        activity = ScheduleActivityFactory.create()
        ScheduleRegistrationFactory.create(activity=activity)

        fieldsets = self.schedule_admin.get_fieldsets(self.request, activity)
        participation_fields = None
        for _title, options in fieldsets:
            fields = options.get('fields')
            if fields and 'team_activity' in fields:
                participation_fields = fields
                break

        self.assertIsNotNone(participation_fields)
        self.assertEqual(participation_fields[0], 'team_registration_warning')


class ScheduleActivityAdminRegistrationWarningTest(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)

    def test_change_form_shows_warning_when_registrations_exist(self):
        activity = ScheduleActivityFactory.create()
        ScheduleRegistrationFactory.create(activity=activity)

        url = reverse('admin:time_based_scheduleactivity_change', args=(activity.pk,))
        page = self.app.get(url)

        self.assertEqual(page.status_code, 200)
        self.assertIn(
            "change between teams/individuals anymore because there are already registrations",
            page.text,
        )


class ScheduleActivityAdminTeamParticipantLimitTest(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)
        self.activity = ScheduleActivityFactory.create(team_activity='teams')
        self.url = reverse('admin:time_based_scheduleactivity_change', args=(self.activity.pk,))

    def test_save_team_participant_limit(self):
        form = self.app.get(self.url).forms['scheduleactivity_form']
        form['team_participant_limit'] = 4
        form.submit()

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.team_participant_limit, 4)

    def test_save_team_participant_limit_of_one(self):
        form = self.app.get(self.url).forms['scheduleactivity_form']
        form['team_participant_limit'] = 1
        form.submit()

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.team_participant_limit, 1)

    def test_zero_team_participant_limit_is_rejected(self):
        form = self.app.get(self.url).forms['scheduleactivity_form']
        form['team_participant_limit'] = 0
        page = form.submit()

        self.assertIn('Ensure this value is greater than or equal to 1.', page.text)
        self.activity.refresh_from_db()
        self.assertIsNone(self.activity.team_participant_limit)

    def test_negative_team_participant_limit_is_rejected(self):
        form = self.app.get(self.url).forms['scheduleactivity_form']
        form['team_participant_limit'] = -1
        page = form.submit()

        self.assertIn('Ensure this value is greater than or equal to 0.', page.text)
        self.activity.refresh_from_db()
        self.assertIsNone(self.activity.team_participant_limit)


class TeamAdminParticipantLimitTest(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)
        self.activity = ScheduleActivityFactory.create(team_activity='teams')
        self.team = TeamFactory.create(activity=self.activity)
        self.other_team = TeamFactory.create(activity=self.activity)
        self.url = reverse('admin:time_based_team_change', args=(self.team.pk,))

    def test_save_participant_limit(self):
        form = self.app.get(self.url).forms['team_form']
        form['participant_limit'] = 4
        form.submit()

        self.team.refresh_from_db()
        self.assertEqual(self.team.participant_limit, 4)
        self.other_team.refresh_from_db()
        self.assertIsNone(self.other_team.participant_limit)

    def test_save_participant_limit_with_activity_default(self):
        self.activity.team_participant_limit = 10
        self.activity.save()

        form = self.app.get(self.url).forms['team_form']
        form['participant_limit'] = 4
        form.submit()

        self.team.refresh_from_db()
        self.assertEqual(self.team.participant_limit, 4)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.team_participant_limit, 10)

    def test_clear_participant_limit(self):
        self.team.participant_limit = 4
        self.team.save()

        form = self.app.get(self.url).forms['team_form']
        form['participant_limit'] = ''
        form.submit()

        self.team.refresh_from_db()
        self.assertIsNone(self.team.participant_limit)

    def test_save_participant_limit_of_one(self):
        form = self.app.get(self.url).forms['team_form']
        form['participant_limit'] = 1
        page = form.submit()
        page.forms['confirm'].submit('confirm')

        self.team.refresh_from_db()
        self.assertEqual(self.team.participant_limit, 1)

    def test_zero_participant_limit_is_rejected(self):
        form = self.app.get(self.url).forms['team_form']
        form['participant_limit'] = 0
        page = form.submit()

        self.assertIn('Ensure this value is greater than or equal to 1.', page.text)
        self.team.refresh_from_db()
        self.assertIsNone(self.team.participant_limit)

    def test_negative_participant_limit_is_rejected(self):
        form = self.app.get(self.url).forms['team_form']
        form['participant_limit'] = -1
        page = form.submit()

        self.assertIn('Ensure this value is greater than or equal to 0.', page.text)
        self.team.refresh_from_db()
        self.assertIsNone(self.team.participant_limit)

    def test_staff_adds_team_member_to_full_team(self):
        self.team.participant_limit = 1
        self.team.save()
        user = BlueBottleUserFactory.create()

        form = self.app.get(self.url).forms['team_form']
        index = int(form['team_members-TOTAL_FORMS'].value)
        fields = [
            (name, str(index + 1) if name == 'team_members-TOTAL_FORMS' else value)
            for name, value in form.submit_fields('_save')
        ]
        fields += [
            (f'team_members-{index}-team', str(self.team.pk)),
            (f'team_members-{index}-user', str(user.pk)),
        ]
        confirmation = self.app.post(self.url, fields)
        self.assertFalse(self.team.team_members.filter(user=user).exists())
        confirmation.forms['confirm'].submit('confirm')

        self.assertTrue(self.team.team_members.filter(user=user, status='active').exists())
        self.team.refresh_from_db()
        self.assertEqual(self.team.status, 'full')

    def schedule_full_team_slot(self):
        self.team.participant_limit = 1
        self.team.save()
        self.team.refresh_from_db()
        self.assertEqual(self.team.status, 'full')
        slot = self.team.slots.get()

        form = self.app.get(
            reverse('admin:time_based_teamscheduleslot_change', args=(slot.pk,))
        ).forms['teamscheduleslot_form']
        start = now() + timedelta(days=7)
        form['start_0'] = start.strftime('%Y-%m-%d')
        form['start_1'] = '10:00'
        form['duration_0'] = 2
        form['duration_1'] = 0
        form['is_online'] = True
        return form.submit()

    def test_staff_schedules_full_team_sees_scheduled_mails(self):
        confirmation = self.schedule_full_team_slot()

        self.assertIn(
            f'Your team has been scheduled for the activity &quot;{self.activity.title}&quot;',
            confirmation.text
        )
        self.assertNotIn('To &quot;&quot;', confirmation.text)

    def test_staff_schedules_full_team_sends_scheduled_mails(self):
        confirmation = self.schedule_full_team_slot()
        mail.outbox = []

        confirmation.forms['confirm'].submit('confirm')

        self.assertIn(
            (self.team.user.email, f'Your team has been scheduled for the activity "{self.activity.title}"'),
            [(message.to[0], message.subject) for message in mail.outbox]
        )


class TeamAdminListTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)
        self.activity = ScheduleActivityFactory.create(
            title='An activity with a title that is far too long to show'
        )
        self.url = reverse('admin:time_based_team_changelist')

    def test_activity_link_truncated(self):
        TeamFactory.create(activity=self.activity)
        page = self.app.get(self.url)

        link = reverse('admin:time_based_scheduleactivity_change', args=(self.activity.pk,))
        self.assertIn(link, page.text)
        self.assertIn('An activity with a title that…', page.text)
        self.assertNotIn(self.activity.title, page.text)

    def test_change_view_has_schedule_slot_inline(self):
        team = TeamFactory.create(activity=self.activity)
        request = RequestFactory().get('/')
        request.user = self.staff_member
        model_admin = TeamAdmin(Team, AdminSite())

        obj = model_admin.get_queryset(request).get(pk=team.pk)
        self.assertIn(TeamScheduleSlotAdminInline, model_admin.get_inlines(request, obj))

    def test_export_as_csv(self):
        captain = BlueBottleUserFactory.create(email='captain@example.com')
        team = TeamFactory.create(activity=self.activity, user=captain, name='The A-team')
        TeamMemberFactory.create(team=team, status='active')

        response = self.app.post(
            self.url,
            {
                'action': 'export_as_csv',
                '_selected_action': [team.pk],
                'index': 0,
            },
        )
        rows = list(csv.reader(response.text.splitlines(), delimiter=';'))

        self.assertEqual(rows[0][2:4], ['Captain', 'Captain email'])
        self.assertEqual(rows[1][1], 'The A-team')
        self.assertEqual(rows[1][3], 'captain@example.com')
        self.assertEqual(rows[1][6], '2')
        self.assertEqual(rows[1][8], self.activity.title)

    def test_sort_by_member_count(self):
        small = TeamFactory.create(activity=self.activity)
        large = TeamFactory.create(activity=self.activity)
        TeamMemberFactory.create(team=small, status='active')
        TeamMemberFactory.create_batch(2, team=large, status='active')
        TeamMemberFactory.create(team=large, status='withdrawn')

        column = list(TeamAdmin.list_display).index('member_count') + 1
        page = self.app.get(self.url, {'o': column})
        teams = [t.pk for t in page.context['cl'].result_list]
        self.assertEqual(teams, [small.pk, large.pk])
        self.assertEqual(page.context['cl'].result_list[1].members_count, 3)

        page = self.app.get(self.url, {'o': -column})
        teams = [t.pk for t in page.context['cl'].result_list]
        self.assertEqual(teams, [large.pk, small.pk])


class DateActivityAdminTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)

    def test_admin_can_delete_activity(self):
        activity = DateActivityFactory.create()
        self.assertEqual(DateActivity.objects.count(), 1)
        url = reverse('admin:time_based_dateactivity_change', args=(activity.id,))
        page = self.app.get(url)
        page = page.click('Delete')
        self.assertFalse(
            "your account doesn't have permission to delete the following types of objects" in page.text,
            "Deleting an activity should not result in an error."
        )
        self.assertTrue(
            "All of the following related items will be deleted" in page.text
        )
        page = page.forms[1].submit().follow()
        self.assertTrue(
            "0 Activities on a date" in page.text
        )
        self.assertEqual(DateActivity.objects.count(), 0)


class RegisteredDateActivityAdminTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)
        self.activity = RegisteredDateActivityFactory.create(initiative=None)
        self.participant = RegisteredDateParticipantFactory.create(activity=self.activity)
        self.initiative = InitiativeFactory.create(status='approved')
        self.url = reverse('admin:time_based_registereddateactivity_change', args=(self.activity.id,))

    def test_adding_initiative_keeps_draft_activity_in_draft(self):
        page = self.app.get(self.url)
        form = page.forms['registereddateactivity_form']
        form['initiative'] = self.initiative.id
        page = form.submit()

        self.assertEqual(page.status_int, 302)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.initiative, self.initiative)
        self.assertEqual(self.activity.status, 'draft')
        self.participant.refresh_from_db()
        self.assertEqual(self.participant.status, 'new')
        self.assertEqual(self.activity.organizer.status, 'new')


class DateActivityAdminScenarioTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)
        self.owner = BlueBottleUserFactory.create()
        self.initiative = InitiativeFactory.create(owner=self.owner, status='approved')

    def test_staff_create_date_activity(self):
        self.activity_list_url = reverse('admin:time_based_dateactivity_changelist')
        page = self.app.get(self.activity_list_url)
        self.assertEqual(page.status, '200 OK')
        page = page.click('Add Activity on a date')
        self.assertEqual(page.status, '200 OK')
        form = page.forms['dateactivity_form']
        form['initiative'] = self.initiative.id
        form['title'] = 'Activity with multiple slots'
        form['description'] = json.dumps({'html': 'Lorem etc', 'delta': ''})
        form['owner'] = self.owner.id
        form['review'] = 'true'
        page = form.submit().follow()
        self.assertEqual(page.status, '200 OK', 'Activity is added, now we can add a slot.')

        page = page.click('Activity with multiple slots', index=0)
        form = page.forms['dateactivity_form']

        self.admin_add_inline_form_entry(form, 'slots')

        form['slots-0-start_0'] = '2030-02-14'
        form['slots-0-start_1'] = '11:00'
        form['slots-0-duration_0'] = 1
        form['slots-0-duration_1'] = 30

        self.admin_add_inline_form_entry(form, 'slots')

        form['slots-1-start_0'] = '2030-02-13'
        form['slots-1-start_1'] = '14:00'
        form['slots-1-duration_0'] = 2
        form['slots-1-duration_1'] = 0

        page = form.submit()
        self.assertEqual(page.status, '200 OK')
        self.assertIn('confirm', page.forms, 'Effects of the new slots need confirmation')

        page = page.forms['confirm'].submit()
        self.assertEqual(page.status_code, 302)
        page = page.follow()

        self.assertEqual(page.status, '200 OK', 'Slots added to the activity')
        activity = DateActivity.objects.get(title='Activity with multiple slots')
        self.assertEqual(activity.slots.count(), 2)

    def test_add_registration(self):
        activity = DateActivityFactory.create(initiative=self.initiative)

        self.assertEqual(activity.registrations.count(), 0)
        url = reverse('admin:time_based_dateactivity_change', args=(activity.pk,))
        page = self.app.get(url)
        form = page.forms['dateactivity_form']
        self.admin_add_inline_form_entry(form, 'registrations')
        form['registrations-0-user'] = BlueBottleUserFactory.create().pk
        form['registrations-0-activity'] = activity.pk
        page = form.submit()
        form = page.forms['confirm']
        form.submit()

        self.assertEqual(activity.registrations.count(), 1)

    def test_add_participant(self):
        activity = DateActivityFactory.create(initiative=self.initiative)
        slot = DateActivitySlotFactory.create(activity=activity)

        self.assertEqual(slot.participants.count(), 0)

        url = reverse('admin:time_based_dateactivityslot_change', args=(slot.pk,))
        page = self.app.get(url)
        form = page.forms['dateactivityslot_form']

        self.admin_add_inline_form_entry(form, 'participants')
        form['participants-0-user'] = BlueBottleUserFactory.create().pk
        form['participants-0-slot'] = slot.pk
        page = form.submit()
        form = page.forms['confirm']
        form.submit()

        self.assertEqual(slot.participants.count(), 1)

    def test_duplicate_activity(self):
        """Test that the 'Duplicate' button in DateActivity admin works correctly."""
        activity = DateActivityFactory.create(
            initiative=self.initiative,
            title='Original Activity',
            description=json.dumps({'html': 'Original description', 'delta': ''}),
            slots=[]
        )
        slot1 = DateActivitySlotFactory.create(
            activity=activity,
            start=now().replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(days=5),
            capacity=10
        )
        DateActivitySlotFactory.create(
            activity=activity,
            start=now().replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(days=6),
            capacity=15
        )
        registration = DateRegistrationFactory.create(activity=activity)
        DateParticipantFactory.create(slot=slot1, activity=activity, registration=registration)

        original_activity_count = DateActivity.objects.count()
        original_slot_count = activity.slots.count()
        original_registration_count = activity.registrations.count()

        url = reverse('admin:time_based_dateactivity_change', args=(activity.pk,))
        page = self.app.get(url)
        self.assertEqual(page.status, '200 OK')

        form = page.forms['dateactivity_form']
        page = form.submit(name='_saveasnew')
        if 'confirm' in page.forms:
            page.forms['confirm'].submit().follow()
        else:
            page.follow()

        self.assertEqual(DateActivity.objects.count(), original_activity_count + 1)

        new_activities = DateActivity.objects.exclude(pk=activity.pk)
        self.assertEqual(new_activities.count(), 1)
        new_activity = new_activities.last()

        self.assertEqual(new_activity.title, activity.title)

        self.assertEqual(new_activity.slots.count(), original_slot_count)
        self.assertEqual(new_activity.slots.count(), 2)

        new_slots = list(new_activity.slots.order_by('start'))
        original_slots = list(activity.slots.order_by('start'))
        for slot in new_slots:
            self.assertEqual(slot.activity_id, new_activity.pk)
        self.assertEqual(new_slots[0].start, original_slots[0].start)
        self.assertEqual(new_slots[1].start, original_slots[1].start)
        self.assertNotEqual(new_slots[0].pk, original_slots[0].pk)
        self.assertNotEqual(new_slots[1].pk, original_slots[1].pk)

        self.assertEqual(new_activity.registrations.count(), 0)
        activity.refresh_from_db()
        self.assertEqual(activity.registrations.count(), original_registration_count)


class DateParticipantAdminTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.staff_member)
        self.supporter = BlueBottleUserFactory.create()
        self.registration = DateRegistrationFactory.create(status='accepted')
        slot = self.registration.activity.slots.first()
        self.participant = DateParticipantFactory.create(
            registration=self.registration,
            slot=slot
        )

    def test_adjusting_contribution(self):
        self.url = reverse('admin:time_based_dateparticipant_change', args=(self.participant.id,))
        page = self.app.get(self.url)
        self.assertEqual(page.status, '200 OK')
        form = page.forms[1]
        form['contributions-0-value_0'] = 0
        form['contributions-0-value_1'] = 0
        page = form.submit()
        self.assertEqual(page.status, '200 OK')
        self.assertTrue('This field is required.' in page.text)

    def test_add_form(self):
        for model in [
            'dateparticipant', 'periodicparticipant', 'scheduleparticipant',
            'deadlineparticipant', 'teamscheduleparticipant', 'teammember',
        ]:
            with self.subTest(model=model):
                page = self.app.get(reverse('admin:time_based_{}_add'.format(model)))
                self.assertEqual(page.status, '200 OK')

    def test_add_date_participant(self):
        slot = self.registration.activity.slots.first()
        page = self.app.get(reverse('admin:time_based_dateparticipant_add'), user=self.staff_member)
        form = page.forms[1]
        form['user'] = self.supporter.pk
        form['slot'] = slot.pk
        page = form.submit(user=self.staff_member).follow(user=self.staff_member)
        self.assertEqual(page.status, '200 OK')

        participant = DateParticipant.objects.get(user=self.supporter)
        self.assertEqual(participant.slot, slot)
        self.assertEqual(participant.activity, slot.activity)

    def test_document(self):
        self.registration.document = PrivateDocumentFactory.create()
        self.registration.save()

        self.url = reverse('admin:time_based_dateregistration_change', args=(self.registration.id,))
        page = self.app.get(self.url)
        self.assertEqual(page.status, '200 OK')

        link = page.html.find("a", {'class': 'private-document-link'})

        self.assertTrue(
            link.attrs['href'].startswith(
                reverse('registration-document', args=(self.registration.pk,))
            )
        )

    def test_add_view(self):
        self.url = reverse('admin:time_based_dateregistration_add')
        page = self.app.get(self.url)
        self.assertEqual(page.status, '200 OK')


class TimeContributionAdminTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.superuser)

    def test_add_without_contributor(self):
        page = self.app.get(reverse('admin:time_based_timecontribution_add'))
        self.assertEqual(page.status, '200 OK')
        form = page.forms['timecontribution_form']
        form['contributor'] = ''
        form['start_0'] = '2026-08-03'
        form['start_1'] = '10:00'
        form['end_0'] = '2026-08-03'
        form['end_1'] = '12:00'
        form['value'] = '02:00:00'
        page = form.submit()
        self.assertEqual(page.status, '200 OK')
        self.assertTrue('contributor' in page.context['adminform'].form.errors)
        self.assertEqual(page.forms['timecontribution_form']['value'].value, '02:00:00')

    def test_change_without_contributor(self):
        contribution = TimeContributionFactory.create(contributor=None)
        page = self.app.get(reverse('admin:time_based_timecontribution_change', args=(contribution.pk,)))
        form = page.forms['timecontribution_form']
        form['value'] = '03:00:00'
        page = form.submit()
        self.assertEqual(page.status, '302 Found')
        contribution.refresh_from_db()
        self.assertIsNone(contribution.contributor)
        self.assertEqual(contribution.value, timedelta(hours=3))

    def test_should_succeed_instantly_without_contributor(self):
        effect = TransitionEffect(TimeContributionStateMachine.succeed)(TimeContribution())
        self.assertFalse(should_succeed_instantly(effect))


class TestSkillAdmin(BluebottleAdminTestCase):

    def setUp(self):
        super(TestSkillAdmin, self).setUp()
        self.site = AdminSite()
        self.skill_admin = SkillAdmin(Skill, self.site)
        self.client.force_login(self.superuser)
        InitiativeFactory.create()

    def test_theme_admin_staf(self):
        url = reverse('admin:time_based_skill_changelist')
        response = self.app.get(url, user=self.staff_member)
        self.assertEqual(response.status, '200 OK')


class DateActivitySlotAdminTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.activity1 = DateActivityFactory.create(
            capacity=None,
            slots=[]
        )
        DateActivitySlotFactory.create(
            activity=self.activity1,
            start=now() + timedelta(days=4),
            capacity=2
        )
        DateActivitySlotFactory.create(
            activity=self.activity1,
            start=now() + timedelta(days=4),
            capacity=3
        )
        DateActivitySlotFactory.create(
            activity=self.activity1,
            start=now() - timedelta(days=3),
            capacity=None
        )
        self.activity2 = DateActivityFactory.create(
            capacity=5,
            slots=[]
        )
        DateActivitySlotFactory.create(
            activity=self.activity2,
            start=now() + timedelta(days=5),
            capacity=None
        )
        DateActivitySlotFactory.create(
            activity=self.activity2,
            start=now() - timedelta(days=1),
            capacity=None
        )
        self.app.set_user(self.staff_member)

    def test_adjusting_contribution(self):
        self.url = reverse('admin:time_based_dateactivityslot_changelist')
        page = self.app.get(self.url)
        self.assertEqual(page.status, '200 OK')
        self.assertTrue('5 slots' in page.text)
        self.assertTrue('<td class="field-attendee_limit">3</td>' in page.text)
        self.assertTrue('<td class="field-attendee_limit">-</td>' in page.text)
        self.assertTrue('<td class="field-attendee_limit">5</td>' in page.text)

        page = page.click('Upcoming')
        self.assertTrue('3 slots' in page.text)


class DuplicateSlotAdminTestCase(BluebottleAdminTestCase):
    extra_environ = {}

    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.activity = DateActivityFactory.create(
            slots=[]
        )
        self.activity.initiative.states.submit()
        self.activity.initiative.states.approve(save=True)
        self.activity.refresh_from_db()
        self.slot = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() - datetime.timedelta(days=1)
        )
        self.activity.states.publish(save=True)
        self.url = reverse('admin:time_based_dateactivityslot_change', args=(self.slot.id,))
        self.app.set_user(self.staff_member)

    def test_duplicate_daily(self):
        page = self.app.get(self.url)
        self.assertEqual(page.status, '200 OK')
        page = page.click('Repeat this slot')

        warning = page.html.find("div", {'class': 'warning'})
        self.assertEqual(
            warning.text.strip(),
            (
                'Ensure the time slot details are correct before repeating, as bulk changes won’t '
                'be possible later.'
            )
        )
        form = page.forms[1]
        form["interval"] = "day"
        form["end"] = str((now() + datetime.timedelta(days=4)).date())
        page = form.submit()
        self.assertEqual(
            page.location,
            f'/en/admin/time_based/dateactivity/{self.activity.id}/change/#/tab/inline_0/'
        )
        page = page.follow()
        self.assertContains(page, '6 Results')
        self.assertEqual(self.activity.slots.count(), 6)
        self.assertEqual(
            [s.start.date() for s in self.activity.slots.all()],
            [datetime.date.today() + timedelta(days=offset) for offset in range(-1, 5)]
        )

    def test_location_without_timezone(self):
        Geolocation.objects.filter(pk=self.slot.location.pk).update(position=Point(51.44, 5.47))
        self.slot.refresh_from_db()
        self.assertIsNone(self.slot.location.timezone)

        page = self.app.get(self.url)
        self.assertEqual(page.status, '200 OK')
        page = page.click('Repeat this slot')
        self.assertEqual(page.status, '200 OK')

    def test_duplicate_reopen(self):
        self.assertEqual(self.activity.status, 'expired')
        page = self.app.get(self.url)
        page = page.click('Repeat this slot')
        form = page.forms[1]
        form["interval"] = "day"
        form["end"] = str((now() + datetime.timedelta(days=4)).date())
        page = form.submit()
        self.assertEqual(
            page.location,
            f'/en/admin/time_based/dateactivity/{self.activity.id}/change/#/tab/inline_0/'
        )
        page = page.follow()
        self.assertContains(page, '6 Results')
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.slots.count(), 6)
        self.assertEqual(self.activity.status, 'open')


class TeamAdminTestCase(BluebottleAdminTestCase):
    extra_environ = {}
    csrf_checks = False
    setup_auth = True

    def setUp(self):
        super().setUp()
        self.app.set_user(self.superuser)
        self.captain = BlueBottleUserFactory.create()
        initiative = InitiativeFactory.create()
        activity = ScheduleActivityFactory.create(
            team_activity='teams', initiative=initiative
        )
        initiative.states.submit()
        initiative.states.approve(save=True)
        activity.states.publish(save=True)
        self.team = TeamFactory.create(activity=activity, user=self.captain)
        self.url = reverse('admin:time_based_team_change', args=(self.team.pk,))

    def _add_team_member(self, send_messages=True):
        self.user = BlueBottleUserFactory.create()
        mail.outbox = []
        page = self.app.get(self.url)
        form = page.forms['team_form']
        self.admin_add_inline_form_entry(form, 'team_members')
        form['team_members-1-user'] = self.user.pk
        page = form.submit()
        self.assertIn('confirm', page.forms)
        form = page.forms['confirm']
        if not send_messages:
            form['send_messages'] = False
        form.submit()

    def test_add_team_member_sends_messages(self):
        self._add_team_member()

        self.assertTrue(self.team.team_members.filter(user=self.user).exists())
        subjects = [(m.to[0], m.subject) for m in mail.outbox]
        self.assertTrue(
            any(to == self.user.email and 'part of' in subject for to, subject in subjects),
            subjects
        )
        self.assertTrue(
            any(to == self.captain.email and 'joined your team' in subject for to, subject in subjects),
            subjects
        )

    def test_add_team_member_without_messages(self):
        self._add_team_member(send_messages=False)

        self.assertTrue(self.team.team_members.filter(user=self.user).exists())
        self.assertEqual(len(mail.outbox), 0)
