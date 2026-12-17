import hashlib
from collections import Counter
from datetime import timedelta

from django.db.models import Count, Sum
from django.db.models.functions import TruncMonth
from django.urls import reverse
from django.utils import timezone

from bluebottle.activities.models import Activity
from bluebottle.files.serializers import IMAGE_SIZES
from bluebottle.initiatives.models import Theme
from bluebottle.organizations.models import Organization
from bluebottle.time_based.models import Registration, TimeContribution

STATUS_GROUPS = {
    'draft': ['draft', 'needs_work', 'submitted'],
    'open': [
        'open', 'running', 'registration_closed', 'on_hold', 'granted', 'processing_payout'
    ],
    'full': ['full'],
    'succeeded': ['succeeded', 'partially_funded'],
}
STATUS_TO_GROUP = {
    status: group for group, statuses in STATUS_GROUPS.items() for status in statuses
}


def get_status_counts(activities):
    counts = dict.fromkeys([*STATUS_GROUPS, 'other'], 0)
    rows = activities.order_by().values('status').annotate(count=Count('id'))
    for row in rows:
        counts[STATUS_TO_GROUP.get(row['status'], 'other')] += row['count']
    return counts


def get_hours_by_month(organization, months=12):
    today = timezone.now().date().replace(day=1)
    keys = []
    for _i in range(months):
        keys.append(today.strftime('%Y-%m'))
        today = (today - timedelta(days=1)).replace(day=1)
    keys.reverse()

    first = timezone.now().replace(
        year=int(keys[0][:4]), month=int(keys[0][5:]), day=1,
        hour=0, minute=0, second=0, microsecond=0
    )
    rows = (
        TimeContribution.objects
        .filter(
            status='succeeded',
            contributor__activity__organization=organization,
            start__gte=first,
        )
        .annotate(month=TruncMonth('start'))
        .order_by()
        .values('month')
        .annotate(total=Sum('value'))
    )
    hours = {row['month'].strftime('%Y-%m'): row['total'].total_seconds() / 3600 for row in rows}
    return [{'month': key, 'hours': hours.get(key, 0.0)} for key in keys]


def get_themes(activities):
    rows = (
        activities.exclude(theme__isnull=True)
        .order_by()
        .values('theme_id')
        .annotate(count=Count('id'))
        .order_by('-count')
    )
    themes = Theme.objects.in_bulk([row['theme_id'] for row in rows])
    return [
        {'name': str(themes[row['theme_id']]), 'count': row['count']}
        for row in rows
    ]


def get_logo_url(organization):
    if organization.logo and organization.logo.file:
        hash = hashlib.md5(organization.logo.file.name.encode('utf-8')).hexdigest()
        url = reverse('organization-logo', args=(organization.pk, IMAGE_SIZES['large']))
        return f'{url}?_={hash}'


def get_partners(organization):
    shared = Counter(
        Activity.objects.filter(organization=organization, host_organization__isnull=False)
        .order_by()
        .values_list('host_organization_id', flat=True)
    )
    hosted = Counter(
        Activity.objects.filter(host_organization=organization, organization__isnull=False)
        .order_by()
        .values_list('organization_id', flat=True)
    )
    partners = Organization.objects.filter(pk__in={*shared, *hosted}).order_by('name')
    return [
        {
            'id': partner.pk,
            'name': partner.name,
            'logo': get_logo_url(partner),
            'shared_activities': shared[partner.pk],
            'hosted_activities': hosted[partner.pk],
        }
        for partner in partners
    ]


def get_dashboard(organization):
    activities = Activity.objects.filter(organization=organization)
    return {
        'status_counts': get_status_counts(activities),
        'pending_registrations': Registration.objects.filter(
            activity__organization=organization, status='new'
        ).count(),
        'hours_by_month': get_hours_by_month(organization),
        'themes': get_themes(activities),
        'partners': get_partners(organization),
    }
