import logging
from builtins import str
from datetime import timedelta
from django.utils.timezone import localtime, now
from django.utils.translation import gettext_lazy as _

from bluebottle.fsm.periodic_tasks import ModelPeriodicTask
from bluebottle.grant_management.effects import GenerateGrantPaymentEffect
from bluebottle.grant_management.models import GrantProvider

logger = logging.getLogger(__name__)


class CreateGrantPaymentTask(ModelPeriodicTask):

    def get_queryset(self):
        current_date = now()
        current_week = current_date.isocalendar()[1]
        local_date = localtime(current_date)
        week_start = local_date.replace(
            hour=0, minute=0, second=0, microsecond=0
        ) - timedelta(days=local_date.weekday())
        all_providers = GrantProvider.objects.all()
        matching_providers = []
        for provider in all_providers:
            frequency = int(provider.payment_frequency)
            if current_week % frequency == 0:
                matching_providers.append(provider.id)

        # Only the automatic run is guarded; GrantProvider.create_payment()
        # (admin button) can still be used at any time.
        return GrantProvider.objects.filter(id__in=matching_providers).exclude(
            payments__created__gte=week_start
        )

    effects = [
        GenerateGrantPaymentEffect
    ]

    def __str__(self):
        return str(_("Create payment for provider with approved payouts."))


GrantProvider.periodic_tasks = [CreateGrantPaymentTask]
