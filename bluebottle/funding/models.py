# -*- coding: utf-8 -*-
import logging
import random
import string
from builtins import object, range

from babel.numbers import get_currency_name
from django.core.exceptions import ValidationError
from django.db import connection, models
from django.db.models import SET_NULL, Count
from django.db.models.aggregates import Sum
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from djchoices import DjangoChoices, ChoiceItem
from future.utils import python_2_unicode_compatible
from moneyed import Money
from multiselectfield import MultiSelectField
from polymorphic.models import PolymorphicModel
from stripe import InvalidRequestError
from tenant_schemas.postgresql_backend.base import FakeTenant

from bluebottle.activities.models import Activity, Contribution, Contributor
from bluebottle.clients import properties
from bluebottle.files.fields import ImageField, PrivateDocumentField
from bluebottle.fsm.triggers import TriggerMixin
from bluebottle.funding.adapters.rabobank import IbanCheckError, RabobankAdapter
from bluebottle.funding.validators import (
    BudgetLineValidator,
    DeadlineMaxValidator,
    DeadlineValidator,
    KYCReadyValidator,
    TargetValidator, TosAcceptedValidator,
)
from bluebottle.funding_stripe.utils import get_stripe
from bluebottle.utils.exchange_rates import convert
from bluebottle.utils.fields import MoneyField
from bluebottle.utils.models import BasePlatformSettings, ValidatedModelMixin

logger = logging.getLogger(__name__)


class PaymentCurrency(models.Model):

    provider = models.ForeignKey('funding.PaymentProvider', on_delete=models.CASCADE)
    code = models.CharField(max_length=3, default='EUR')
    min_amount = models.DecimalField(default=5.0, decimal_places=2, max_digits=10)
    max_amount = models.DecimalField(null=True, blank=True, decimal_places=2, max_digits=10)

    default1 = models.DecimalField(decimal_places=2, max_digits=10)
    default2 = models.DecimalField(decimal_places=2, max_digits=10)
    default3 = models.DecimalField(decimal_places=2, max_digits=10)
    default4 = models.DecimalField(decimal_places=2, max_digits=10)

    class Meta(object):
        verbose_name = _('Payment currency')
        verbose_name_plural = _('Payment currencies')


@python_2_unicode_compatible
class PaymentProvider(PolymorphicModel):

    title = 'Payment Service Provider'
    provider = 'default'

    public_settings = {}
    private_settings = {}

    refund_enabled = False

    @property
    def available_currencies(self):
        currencies = []
        for method in self.payment_methods:
            for cur in method.currencies:
                if cur not in currencies:
                    currencies.append(cur)
        return currencies

    @classmethod
    def get_currency_choices(cls):
        currencies = []
        if isinstance(connection.tenant, FakeTenant):
            currencies = [('EUR', 'Euro')]
        else:
            for provider in cls.objects.all():
                for cur in provider.paymentcurrency_set.all():
                    currency = (cur.code, get_currency_name(cur.code))
                    if currency not in currencies:
                        currencies.append(currency)
        return currencies

    def get_currency_settings(self, code):
        """
        Return the settings for a currency
        """
        if self.pk:
            try:
                return self.paymentcurrency_set.get(code=code)
            except PaymentCurrency.DoesNotExist:
                pass
        return None

    @classmethod
    def get_default_currency(cls):
        if len(cls.get_currency_choices()):
            return cls.get_currency_choices()[0]
        return 'EUR'

    @property
    def payment_methods(self):
        return []

    def __str__(self):
        return str(self.polymorphic_ctype)

    @property
    def name(self):
        return self.__class__.__name__.replace('PaymentProvider', '').lower()

    def save(self, **kwargs):
        created = False
        if self.pk is None:
            created = True
        model = super(PaymentProvider, self).save(**kwargs)
        if created:
            for currency in self.available_currencies:
                PaymentCurrency.objects.create(
                    provider=self,
                    code=currency,
                    min_amount=5,
                    default1=10,
                    default2=20,
                    default3=50,
                    default4=100,
                )
        return model


class Funding(Activity):

    deadline = models.DateTimeField(
        _('deadline'),
        null=True,
        blank=True,
        help_text=_('If you enter a deadline, leave the duration field empty. This will override the duration.')
    )

    duration = models.PositiveIntegerField(
        _('duration'),
        null=True,
        blank=True,
        help_text=_('If you enter a duration, leave the deadline field empty for it to be automatically calculated.')
    )

    target = MoneyField(default=Money(0, 'EUR'), null=True, blank=True)
    amount_matching = MoneyField(default=Money(0, 'EUR'), null=True, blank=True)
    amount_donated = MoneyField(default=Money(0, 'EUR'), null=True, blank=True)
    amount_pledged = MoneyField(default=Money(0, 'EUR'), null=True, blank=True)

    impact_location = models.ForeignKey(
        'geo.Geolocation',
        null=True, blank=True,
        related_name='funding_activities',
        on_delete=models.SET_NULL
    )

    country = models.ForeignKey('geo.Country', null=True, blank=True, on_delete=models.SET_NULL)
    bank_account = models.ForeignKey('funding.BankAccount', null=True, blank=True, on_delete=SET_NULL)
    started = models.DateTimeField(
        _('started'),
        null=True,
        blank=True,
    )

    needs_review = True

    @property
    def readonly_fields(self):
        readonly_fields = super().readonly_fields

        if hasattr(self, 'origin') and self.origin:
            readonly_fields = readonly_fields + [
                'start', 'deadline', 'target',
                'duration', 'impact_location',
            ]

        if self.status not in ('draft', 'needs_work', 'submitted'):
            readonly_fields = readonly_fields + [
                'start', 'deadline', 'target'
            ]

        return readonly_fields

    validators = [
        DeadlineValidator,
        DeadlineMaxValidator,
        TargetValidator,
        BudgetLineValidator,
        KYCReadyValidator,
        TosAcceptedValidator
    ]

    auto_approve = False

    activity_type = _('Crowdfunding campaign')

    @property
    def partner_organization(self):
        if (
            self.bank_account
            and self.bank_account.connect_account
            and self.bank_account.connect_account.partner_organization
        ):
            return self.bank_account.connect_account.partner_organization
        if self.initiative.organization:
            return self.initiative.organization

    def admin_clean(self):
        for val in self.validators:
            validator = val(self)
            if not validator.is_valid():
                raise ValidationError(validator.message)

    @property
    def required_fields(self):
        settings = FundingPlatformSettings.load()

        fields = super().required_fields + [
            "title",
            "description.html",
            "target",
        ]

        if settings.public_accounts:
            fields.append('bank_account')

        if not self.duration:
            fields.append('deadline')

        return fields

    class JSONAPIMeta(object):
        resource_name = 'activities/fundings'

    class Meta(object):
        verbose_name = _("Funding")
        verbose_name_plural = _("Funding Activities")
        permissions = (
            ('api_read_funding', 'Can view funding through the API'),
            ('api_add_funding', 'Can add funding through the API'),
            ('api_change_funding', 'Can change funding through the API'),
            ('api_delete_funding', 'Can delete funding through the API'),

            ('api_read_own_funding', 'Can view own funding through the API'),
            ('api_add_own_funding', 'Can add own funding through the API'),
            ('api_change_own_funding', 'Can change own funding through the API'),
            ('api_delete_own_funding', 'Can delete own funding through the API'),
        )

    def update_amounts(self):
        from bluebottle.funding.utils import calculate_total

        from .states import DonorStateMachine

        if not self.has_deleted_data:
            donations = self.donations.filter(
                status__in=(
                    DonorStateMachine.succeeded.value,
                    DonorStateMachine.activity_refunded.value,
                )
            )
            currency = self.target.currency if self.target else properties.DEFAULT_CURRENCY

            self.amount_donated = calculate_total(donations, currency)
            self.amount_pledged = calculate_total(
                donations.filter(
                    donor__payment__pledgepayment__isnull=False
                ),
                currency
            )
            self.save()

    @property
    def total_budget(self):
        budget_lines = self.budget_lines.all()
        total_amount = sum(line.amount.amount for line in budget_lines)
        return Money(currency=self.target.currency, amount=total_amount)

    @property
    def activity_date(self):
        return self.deadline

    @property
    def donations(self):
        if self.pk:
            return self.contributors.instance_of(Donor)
        else:
            return Donor.objects.none()

    @property
    def genuine_amount_donated(self):
        """
        The sum of all contributors (donations) without pledges converted to the targets currency
        """
        return self.amount_donated - self.amount_pledged

    @property
    def amount_raised(self):
        """
        The sum of amount donated + amount matching
        """
        if self.target:
            currency = self.target.currency
        else:
            currency = 'EUR'
        total = convert(self.amount_donated, currency)
        if self.amount_matching:
            total += convert(
                self.amount_matching,
                currency
            )
        return total

    @property
    def payout_account(self):
        if self.bank_account:
            return self.bank_account.connect_account
        else:
            return self.owner.funding_payout_account.first()

    @property
    def stats(self):
        from .states import DonorStateMachine
        stats = self.donations.filter(
            status=DonorStateMachine.succeeded.value
        ).aggregate(
            count=Count('user__id')
        )
        stats['amount'] = {'amount': self.amount_raised.amount, 'currency': str(self.amount_raised.currency)}
        return stats

    def save(self, *args, **kwargs):
        if self.target and self.pk:
            for reward in self.rewards.all():
                if reward.amount and not reward.amount.currency == self.target.currency:
                    reward.amount = Money(reward.amount.amount, self.target.currency)
                    reward.save()

            for line in self.budget_lines.all():
                if self.target and not line.amount.currency == self.target.currency:
                    line.amount = Money(line.amount.amount, self.target.currency)
                    line.save()

        super(Funding, self).save(*args, **kwargs)


@python_2_unicode_compatible
class Reward(models.Model):
    """
    Rewards for donations
    """
    amount = MoneyField(_('Amount'))
    title = models.CharField(_('Title'), max_length=200)
    description = models.CharField(_('Description'), max_length=500, null=True, blank=True)
    activity = models.ForeignKey(
        'funding.Funding', verbose_name=_('Activity'), related_name='rewards', on_delete=models.CASCADE
    )
    limit = models.IntegerField(
        _('Limit'),
        null=True,
        blank=True,
        help_text=_('How many of this rewards are available')
    )

    created = models.DateTimeField(default=timezone.now)
    updated = models.DateTimeField(auto_now=True)

    @property
    def count(self):
        from .states import DonorStateMachine
        return self.donations.filter(
            status=DonorStateMachine.succeeded.value
        ).count()

    def __str__(self):
        return self.title

    class Meta(object):
        ordering = ['-activity__created', 'amount']
        verbose_name = _("Gift")
        verbose_name_plural = _("Gifts")

    class JSONAPIMeta(object):
        resource_name = 'activities/rewards'

    def delete(self, *args, **kwargs):
        if self.count:
            raise ValueError(_('Not allowed to delete a reward with successful donations.'))

        return super(Reward, self).delete(*args, **kwargs)


@python_2_unicode_compatible
class BudgetLine(models.Model):
    """
    BudgetLine: Entries to the Activity Budget sheet.
    """
    activity = models.ForeignKey(
        'funding.Funding', related_name='budget_lines', on_delete=models.CASCADE
    )
    description = models.CharField(_('description'), max_length=255, default='')

    amount = MoneyField()

    created = models.DateTimeField(default=timezone.now)
    updated = models.DateTimeField(auto_now=True)

    class JSONAPIMeta(object):
        resource_name = 'activities/budget-lines'

    class Meta(object):
        verbose_name = _('budget line')
        verbose_name_plural = _('budget lines')

    def __str__(self):
        return u'{0} - {1}'.format(self.description, self.amount)


@python_2_unicode_compatible
class Fundraiser(models.Model):
    owner = models.ForeignKey(
        'members.Member', related_name="funding_fundraisers", on_delete=models.CASCADE
    )
    activity = models.ForeignKey(
        'funding.Funding',
        verbose_name=_("activity"),
        related_name="fundraisers",
        on_delete=models.CASCADE
    )

    title = models.CharField(_("title"), max_length=255)
    description = models.TextField(_("description"), blank=True)

    image = ImageField(blank=True, null=True)

    amount = MoneyField(_("amount"))
    deadline = models.DateTimeField(_('deadline'), null=True, blank=True)

    created = models.DateTimeField(default=timezone.now)
    updated = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.title

    @cached_property
    def amount_donated(self):
        from .states import DonorStateMachine
        donations = self.donations.filter(
            status__in=[
                DonorStateMachine.succeeded.value,
                DonorStateMachine.activity_refunded.value,
            ]
        )

        totals = [
            Money(data['amount__sum'], data['amount_currency']) for data in
            donations.values('amount_currency').annotate(Sum('amount')).order_by()
        ]

        totals = [convert(amount, self.amount.currency) for amount in totals]

        return sum(totals) or Money(0, self.amount.currency)

    class Meta(object):
        verbose_name = _('fundraiser')
        verbose_name_plural = _('fundraisers')


@python_2_unicode_compatible
class Payout(TriggerMixin, models.Model):
    activity = models.ForeignKey(
        'funding.Funding',
        verbose_name=_("activity"),
        related_name="payouts",
        on_delete=models.CASCADE
    )
    provider = models.CharField(max_length=100)
    currency = models.CharField(max_length=5)

    status = models.CharField(max_length=40)

    date_approved = models.DateTimeField(_('approved'), null=True, blank=True)
    date_started = models.DateTimeField(_('started'), null=True, blank=True)
    date_completed = models.DateTimeField(_('completed'), null=True, blank=True)

    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    @classmethod
    def generate(cls, activity):
        from bluebottle.grant_management.models import GrantApplication

        if isinstance(activity, Funding):
            from .states import PayoutStateMachine
            for payout in cls.objects.filter(activity=activity):
                if payout.status == PayoutStateMachine.new.value:
                    payout.delete()
                elif payout.donations.count() == 0:
                    raise AssertionError('Payout without donations already started!')

            ready_donations = activity.donations.filter(status='succeeded', donor__payout__isnull=True)
        elif isinstance(activity, GrantApplication):
            ready_donations = activity.grants.filter(status='new', donor__payout__isnull=True)

        groups = set([
            (don.payout_amount_currency, don.payment.provider) for don in
            ready_donations
        ])
        for currency, provider in groups:
            donations = [
                don for don in
                ready_donations.filter(donor__payout_amount_currency=currency)
                if don.payment.provider == provider
            ]
            payout = cls.objects.create(
                activity=activity,
                provider=provider,
                currency=currency
            )
            for donation in donations:
                donation.payout = payout
                donation.save()

    @property
    def total_amount(self):
        if self.currency:
            return Money(self.donations.aggregate(total=Sum('payout_amount'))['total'] or 0, self.currency)
        return self.donations.aggregate(total=Sum('amount'))['total']

    class Meta(object):
        verbose_name = _('Funding payout')
        verbose_name_plural = _('Funding payouts')

    def __str__(self):
        return '{} #{} {}'.format(_('Payout'), self.id, self.activity.title)


@python_2_unicode_compatible
class Donor(Contributor):
    """
    A donation to a crowdfunding campaign.
    """
    include_in_documentation = True
    amount = MoneyField()
    payout_amount = MoneyField()
    client_secret = models.CharField(max_length=32, blank=True, null=True)
    reward = models.ForeignKey(
        Reward, null=True, blank=True, related_name="donations", on_delete=models.CASCADE
    )
    fundraiser = models.ForeignKey(
        Fundraiser, null=True, blank=True, related_name="donations", on_delete=models.CASCADE
    )
    name = models.CharField(max_length=200, null=True, blank=True,
                            verbose_name=_('Fake name'),
                            help_text=_('Override donor name / Name for guest donation'))
    anonymous = models.BooleanField(_('anonymous'), default=False)
    payout = models.ForeignKey(
        'funding.Payout', null=True, blank=True, on_delete=SET_NULL, related_name='donations'
    )

    def save(self, *args, **kwargs):
        if not self.user and not self.client_secret:
            self.client_secret = ''.join(random.choice(string.ascii_lowercase) for i in range(32))

        if not self.payout_amount:
            self.payout_amount = self.amount

        super(Donor, self).save(*args, **kwargs)

    @property
    def date(self):
        return self.created

    @property
    def available_payment_methods(self):
        payment_methods = self.activity.bank_account.payment_methods
        return payment_methods

    @property
    def payment_method(self):
        if not self.payment:
            return None
        return self.payment.type

    class Meta(object):
        verbose_name = _('Donation')
        verbose_name_plural = _('Donations')

    class JSONAPIMeta(object):
        resource_name = 'contributors/donations'


@python_2_unicode_compatible
class MoneyContribution(Contribution):
    """
    A donation contribution, for reporting purposes.
    """
    include_in_documentation = True

    value = MoneyField()

    class Meta(object):
        verbose_name = _('Donation')
        verbose_name_plural = _('Contributions')


@python_2_unicode_compatible
class Payment(TriggerMixin, PolymorphicModel):
    """
    A payment related to a donation to a crowdfunding campaign.
    """
    include_in_documentation = True

    status = models.CharField(max_length=40)

    created = models.DateTimeField(default=timezone.now)
    updated = models.DateTimeField(default=timezone.now)

    donation = models.OneToOneField(Donor, related_name='payment', on_delete=models.CASCADE)

    @property
    def can_update(self):
        return hasattr(self, 'update')

    @property
    def can_refund(self):
        return hasattr(self, 'refund')

    def save(self, *args, **kwargs):
        self.updated = timezone.now()

        super(Payment, self).save(*args, **kwargs)

    def __str__(self):
        return "{} - {}".format(self.polymorphic_ctype, self.id)

    class Meta(object):
        permissions = (
            ('refund_payment', 'Can refund payments'),
        )


class LegacyPayment(Payment):
    method = models.CharField(max_length=100)
    data = models.TextField()

    provider = 'legacy'


class PaymentMethod(object):
    code = ''
    provider = ''
    name = ''
    currencies = []
    countries = []

    def __init__(self, provider, code, name=None, currencies=None, countries=None):
        self.provider = provider
        self.code = code
        if name:
            self.name = name
        else:
            self.name = code
        if currencies:
            self.currencies = currencies
        if countries:
            self.countries = countries

    @property
    def id(self):
        return "{}-{}".format(self.provider, self.code)

    @property
    def pk(self):
        return self.id

    class JSONAPIMeta(object):
        resource_name = 'payments/payment-methods'


@python_2_unicode_compatible
class PayoutAccount(TriggerMixin, ValidatedModelMixin, PolymorphicModel):
    status = models.CharField(max_length=40)

    owner = models.ForeignKey(
        'members.Member',
        related_name='funding_payout_account',
        on_delete=models.CASCADE
    )

    created = models.DateTimeField(_('created'), default=timezone.now)
    updated = models.DateTimeField(_('updated'), auto_now=True)
    reviewed = models.BooleanField(_('reviewed'), default=False)

    public = models.BooleanField(
        _('Public payout account'),
        default=False,
        help_text=_((
            "Allow users to choose this payout account when setting up a "
            "crowdfunding campaign (only applies if crowdfunding for public "
            "payout accounts is enabled)."
        ))
    )

    partner_organization = models.ForeignKey(
        'organizations.Organization',
        blank=True, null=True,
        related_name='payout_accounts',
        verbose_name=_('Partner organisation'),
        on_delete=models.SET_NULL
    )

    @property
    def funding(self):
        if self.id:
            return Funding.objects.filter(
                bank_account__in=self.external_accounts.all()
            ).all()
        else:
            return Funding.objects.none()

    @property
    def grant_application(self):
        from bluebottle.grant_management.models import GrantApplication
        if self.id:
            return GrantApplication.objects.filter(
                bank_account__in=self.external_accounts.all()
            ).all()
        return GrantApplication.objects.none()

    def __str__(self):
        return "Payout account #{}".format(self.id)


class PlainPayoutAccount(PayoutAccount):
    document = PrivateDocumentField(
        blank=True, null=True, on_delete=models.deletion.SET_NULL, view_name='kyc-document'
    )

    ip_address = models.GenericIPAddressField(_('IP address'), blank=True, null=True, default=None)

    @property
    def verified(self):
        return self.reviewed

    class Meta(object):
        verbose_name = _('Plain KYC account')
        verbose_name_plural = _('Plain KYC accounts')

    class JSONAPIMeta(object):
        resource_name = 'payout-accounts/plains'

    @property
    def required_fields(self):
        required = []
        if self.status == 'new':
            required.append('document')
        return required

    def __str__(self):
        return "KYC account for {}".format(self.owner.full_name)


@python_2_unicode_compatible
class BankAccount(TriggerMixin, PolymorphicModel):
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    reviewed = models.BooleanField(default=False)

    provider = 'default'

    connect_account = models.ForeignKey(
        'funding.PayoutAccount',
        null=True, blank=True,
        related_name='external_accounts',
        on_delete=models.CASCADE
    )

    status = models.CharField(max_length=40)

    @property
    def parent(self):
        return self.connect_account

    @property
    def ready(self):
        return True

    @property
    def owner(self):
        return self.connect_account.owner

    provider_class = None

    @property
    def type(self):
        return self.provider_class().name

    @property
    def funding(self):
        return self.funding_set.order_by('-created').first()

    @property
    def payment_methods(self):
        try:
            currencies = [f.target.currency for f in self.funding_set.all() if f.target]
            provider = self.provider_class.objects.filter(paymentcurrency__code__in=currencies).first()
            return provider.payment_methods
        except (AttributeError, self.provider_class.DoesNotExist) as e:
            logging.error(e)
            return []

    class JSONAPIMeta(object):
        resource_name = 'payout-accounts/external-accounts'

    public_data = {}

    def __str__(self):
        return "Bank account #{}".format(self.id)

    class Meta:
        ordering = ('id',)


class BusinessTypeChoices(DjangoChoices):
    individual = ChoiceItem(
        'individual',
        label=_("Individual person")
    )
    non_profit = ChoiceItem(
        'non_profit',
        label=_("Non-profit organization")
    )

    company = ChoiceItem(
        'company',
        label=_("Commercial company")
    )


class FundingPlatformSettings(BasePlatformSettings):

    anonymous_donations = models.BooleanField(
        _('Hide names from all donations'), default=False
    )
    public_accounts = models.BooleanField(
        _('Crowdfunding for verified organisations'),
        default=False,
        help_text=_(
            'When enabled, campaign initiators must select from a list of organisations with a '
            'public payout account that will receive the raised money, rather than providing the '
            'bank account details themselves.'
        )
    )

    enable_iban_check = models.BooleanField(
        _('Do IBAN bank account number vs. name checks'),
        default=False,
        help_text=_(
            'In the KYC flow do a check to see if bank account number and name match. '
            'This will be done by the Surepay API, and only Dutch IBANs are supported. '
        )
    )

    fixed_target = models.BooleanField(
        _('Limit donations'),
        default=False,
        help_text=_(
            'Automatically stop accepting donations once the target is reached.'
        )
    )

    matching_name = models.CharField(
        _('Name to use for match funding'),
        max_length=60,
        null=True,
        blank=True,
        help_text=_('Change this if you want to use something else then the platform name for matching amounts.')
    )

    business_types = MultiSelectField(
        _('verification types'),
        max_length=300,
        choices=BusinessTypeChoices.choices,
        default=[BusinessTypeChoices.individual]
    )

    @property
    def stripe_publishable_key(self):
        from bluebottle.funding_stripe.utils import get_stripe_settings
        settings = get_stripe_settings()
        if settings:
            return settings['publishable_key']
        return ""

    class Meta(object):
        verbose_name_plural = _('funding settings')
        verbose_name = _('funding settings')


class IbanCheck(models.Model):

    MATCH_CHOICES = (
        ('match', _('Match')),
        ('mistype', _('Mistype')),
        ('close_match', _('Close match')),
        ('no_match', _('No match')),
        ('could_not_match', _('Could not match')),
    )

    fingerprint = models.CharField(max_length=100, blank=True, null=True)

    iban = ''
    token = ''
    suggestion = ''

    hashed_iban = models.CharField(
        max_length=64,
        help_text=_('Hashed IBAN to check against')
    )
    matched = models.CharField(
        help_text=_('Result of the IBAN check'),
        max_length=100,
        choices=MATCH_CHOICES,
        default='no_match',
    )

    name = models.CharField(
        max_length=255, blank=True, null=True,
        help_text=_('Name of the account holder')
    )
    result = models.JSONField(null=True)

    def get_stripe_token(self):
        stripe = get_stripe()
        iban = self.iban
        # For testing we convert Surepay test number to Stripe test number
        if iban == 'NL78RABO5394792070':
            iban = 'NL39RABO0300065264'
        token = stripe.Token.create(
            bank_account={
                "currency": "EUR",
                "account_holder_name": self.name,
                "account_holder_type": "individual",
                "account_number": iban,
            }
        )
        return token

    def check_iban(self):
        adapter = RabobankAdapter()

        try:
            result = adapter.check_iban_name(self.iban, self.name)
        except IbanCheckError as error:
            return error.message
        self.result = result
        matched = result.get('nameMatchResult', 'no_match').lower()
        self.matched = matched if matched in dict(self.MATCH_CHOICES) else 'no_match'

        if self.matched in ('close_match', 'mistype'):
            self.name = self.result.get('nameSuggestion', self.name)
        if self.matched in ('no_match', 'could_not_match'):
            return _('The name does not match the account number.')
        else:
            try:
                token = self.get_stripe_token()
                self.token = token.id
                self.fingerprint = token.bank_account.fingerprint
            except InvalidRequestError as error:
                return getattr(error.error, 'message', _("Unknown error"))
        self.save()


from bluebottle.funding.periodic_tasks import *  # noqa
