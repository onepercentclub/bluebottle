import io

from django.db.models.functions import Coalesce
import qrcode
from PIL import Image, UnidentifiedImageError
from django.contrib.contenttypes.models import ContentType
from django.contrib.gis.geos import Point
from django.db.models import F, Q
from django.http import HttpResponse, HttpResponseBadRequest
from django.utils.timezone import now
from rest_framework import response, filters
from rest_framework.permissions import IsAuthenticated
from rest_framework.throttling import UserRateThrottle
from rest_framework_json_api.views import AutoPrefetchMixin

from bluebottle.activities.filters import ActivitySearchFilter
from bluebottle.activities.models import (
    Activity, Contributor, Invite, Contribution, ActivityQuestion, ActivityAnswer,
    FileUploadAnswer, ActivityMessage,
)
from bluebottle.activities.permissions import ActivityOwnerPermission
from bluebottle.activities.serializers.serializers import (
    ActivityLocation,
    ActivityLocationSerializer,
    ActivitySerializer,
    ActivityTransitionSerializer,
    RelatedActivityImageSerializer,
    RelatedActivityImageContentSerializer,
    ActivityPreviewSerializer,
    ActivityImageSerializer,
    ContributionSerializer,
    ActivityQuestionSerializer,
    FileUploadAnswerDocumentSerializer,
    ActivityAnswerSerializer,
    ActivityMessageSerializer,
)
from bluebottle.activities.utils import InviteSerializer
from bluebottle.activity_links.models import LinkedActivity
from bluebottle.bluebottle_drf2.renderers import ElasticSearchJSONAPIRenderer
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.files.models import RelatedImage
from bluebottle.files.views import ImageContentView
from bluebottle.initiatives.models import InitiativePlatformSettings
from bluebottle.initiatives.permissions import ContactActivityManagerPermission
from bluebottle.members.models import MemberPlatformSettings
from bluebottle.notifications.models import NotificationPlatformSettings
from bluebottle.segments.views import ClosedSegmentActivityViewMixin
from bluebottle.transitions.views import TransitionList
from bluebottle.utils.permissions import (
    OneOf, ResourcePermission, ResourceOwnerPermission, TenantConditionalOpenClose
)
from bluebottle.utils.views import (
    ListAPIView, JsonApiViewMixin, RetrieveUpdateDestroyAPIView,
    CreateAPIView, RetrieveAPIView, JsonApiElasticSearchPagination, JsonApiPagination,
    PrivateFileView
)


class ActivityLocationList(JsonApiViewMixin, ListAPIView):
    serializer_class = ActivityLocationSerializer
    pagination_class = None
    model = Activity
    queryset = Activity.objects.all()
    permission_classes = (
        TenantConditionalOpenClose,
    )

    def get_statuses(self, upcoming):
        if not upcoming:
            return ["succeeded", "open", "full", "running", "registration_closed"]

        statuses = ["open", "running"]
        if InitiativePlatformSettings.load().include_full_activities:
            statuses += ["full", "registration_closed"]
        return statuses

    def get_queryset(self):
        queryset = super().get_queryset()

        upcoming = self.request.query_params.get('filter[upcoming]') == '1'
        statuses = self.get_statuses(upcoming)

        type_filter = self.request.query_params.get('filter[type]')
        if self.request.user:
            if (
                type_filter == 'office_subregion' and
                self.request.user.location and
                self.request.user.location.subregion

            ):
                subregion = self.request.user.location.subregion
                queryset = queryset.filter(
                    office_location__subregion=subregion
                )
            elif (
                type_filter == 'office_region' and
                self.request.user.location and
                self.request.user.location.subregion and
                self.request.user.location.subregion.region
            ):
                region = self.request.user.location.subregion.region
                queryset = queryset.filter(
                    office_location__subregion__region=region
                )

        queryset = queryset.filter(status__in=statuses)

        collects = [
            activity for activity
            in queryset.annotate(
                position=F('collectactivity__location__position'),
                location_id=F('collectactivity__location__pk')
            ).exclude(position=Point(0, 0)).filter(position__isnull=False)
        ]

        periodics = [
            activity for activity
            in queryset.annotate(
                position=F('timebasedactivity__periodicactivity__location__position'),
                location_id=F('timebasedactivity__periodicactivity__location__pk')
            ).exclude(position=Point(0, 0)).filter(position__isnull=False)
        ]

        deadlines = [
            activity for activity
            in queryset.annotate(
                position=F('timebasedactivity__deadlineactivity__location__position'),
                location_id=F('timebasedactivity__deadlineactivity__location__pk')
            ).exclude(position=Point(0, 0)).filter(position__isnull=False)
        ]

        schedules = [
            activity for activity
            in queryset.annotate(
                position=F('timebasedactivity__scheduleactivity__location__position'),
                location_id=F('timebasedactivity__scheduleactivity__location__pk')
            ).exclude(position=Point(0, 0)).filter(position__isnull=False)
        ]

        date_locations = queryset.annotate(
            position=F('timebasedactivity__dateactivity__slots__location__position'),
            location_id=F('timebasedactivity__dateactivity__slots__location__pk'),
            slot_status=F('timebasedactivity__dateactivity__slots__status')
        ).exclude(position=Point(0, 0)).filter(position__isnull=False)
        if upcoming:
            date_locations = date_locations.exclude(slot_status__in=('finished', 'cancelled'))
        dates = list(date_locations)

        fundings = [
            activity for activity
            in queryset.annotate(
                position=F('funding__initiative__place__position'),
                location_id=F('funding__initiative__place__pk')
            ).exclude(position=Point(0, 0)).filter(position__isnull=False)
        ]

        if not type_filter or type_filter == 'all':
            linked_locations = LinkedActivity.objects.filter(
                status__in=statuses,
                archived=False
            ).annotate(
                deadline_position=F('linkeddeadlineactivity__location__position'),
                collect_position=F('linkedcollectcampaign__location__position'),
                schedule_position=F('linkedscheduleactivity__location__position'),
                periodic_position=F('linkedperiodicactivity__location__position'),
                funding_position=F('linkedfunding__location__position'),
                date_position=F('linkeddateactivity__slots__location__position'),

                deadline_location_id=F('linkeddeadlineactivity__location__pk'),
                collect_location_id=F('linkedcollectcampaign__location__pk'),
                schedule_location_id=F('linkedscheduleactivity__location__pk'),
                periodic_location_id=F('linkedperiodicactivity__location__pk'),
                funding_location_id=F('linkedfunding__location__pk'),
                date_location_id=F('linkeddateactivity__slots__location__pk'),
            ).annotate(
                position=Coalesce(
                    'deadline_position', 'collect_position', 'schedule_position', 'periodic_position',
                    'funding_position', 'date_position'
                ),
                location_id=Coalesce(
                    'deadline_location_id', 'collect_location_id', 'schedule_location_id', 'periodic_location_id',
                    'funding_location_id', 'date_location_id'
                ),
                slot_end=Coalesce('linkeddateactivity__slots__end', 'linkeddateactivity__slots__start'),
            ).exclude(position=Point(0, 0)).filter(
                position__isnull=False
            )
            if upcoming:
                linked_locations = linked_locations.filter(
                    Q(slot_end__isnull=True) | Q(slot_end__gte=now())
                )
            links = list(linked_locations)
        else:
            links = []

        fallback_created = now()
        locations = list(set(
            ActivityLocation(
                pk=f'{model.__class__.__name__}-{model.pk}-{model.location_id}',
                created=model.created if hasattr(model, 'created') else fallback_created,
                position=model.position,
                activity=model,
            ) for model in collects + dates + periodics + schedules + deadlines + fundings + links
        ))

        return sorted(locations, key=lambda location: location.created, reverse=True)


class ActivityPreviewList(JsonApiViewMixin, ListAPIView):
    serializer_class = ActivityPreviewSerializer
    model = Activity
    pagination_class = JsonApiElasticSearchPagination
    renderer_classes = (ElasticSearchJSONAPIRenderer,)

    def list(self, request, *args, **kwargs):
        result = self.filter_queryset(None)

        page = self.paginate_queryset(result)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(result, many=True)
        return response.Response(serializer.data)

    filter_backends = (
        ActivitySearchFilter,
    )

    permission_classes = (
        OneOf(ResourcePermission, ActivityOwnerPermission),
    )


class ActivityList(JsonApiViewMixin, AutoPrefetchMixin, ListAPIView):
    queryset = Activity.objects.all()
    serializer_class = ActivitySerializer
    model = Activity

    permission_classes = (
        IsAuthenticated,
        OneOf(ResourcePermission, ActivityOwnerPermission),
    )

    prefetch_for_includes = {
        'initiative': ['initiative'],
        'location': ['location'],
        'owner': ['owner'],
        'contributors': ['contributors']
    }

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        return queryset.filter(
            Q(owner=user) |
            Q(initiative__owner=user) |
            Q(initiative__activity_managers=user)
        )


class ActivityDetailView(
    JsonApiViewMixin, ClosedSegmentActivityViewMixin, RetrieveUpdateDestroyAPIView
):
    queryset = Activity.objects.all()
    serializer_class = ActivitySerializer
    lookup_field = 'pk'

    @property
    def model(self):
        return self.queryset.model

    permission_classes = (
        OneOf(ResourcePermission, ActivityOwnerPermission),
    )

    def get_queryset(self, *args, **kwargs):
        qs = super().get_queryset(*args, **kwargs)
        qs = qs.select_related(
            'owner',
            'initiative',
            'theme',
            'organization',
            'host_organization',
            'office_location',
            'initiative__owner',
            'initiative__reviewer',
            'initiative__promoter',
            'initiative__theme',
            'initiative__place',
            'initiative__location',
            'initiative__image',
            'initiative__organization',
            'initiative__organization_contact',
        ).prefetch_related(
            'categories',
            'initiative__categories',
            'initiative__activity_managers',
        )
        return qs


class ContributionPagination(JsonApiPagination):
    page_size = 8
    max_page_size = None


class ContributionList(JsonApiViewMixin, ListAPIView):
    model = Contributor

    def get_queryset(self, *args, **kwargs):
        upcoming = self.request.query_params.get("filter[upcoming]") == "1"

        queryset = Contribution.objects.filter(
            contributor__user=self.request.user,
        ).exclude(
            contributor__status__in=['expired', 'failed'],
        ).exclude(
            effortcontribution__contribution_type='organizer',
        ).exclude(
            timecontribution__contribution_type='preparation',
        ).prefetch_related(
            'contributor',
            'contributor__activity',
            'contributor__activity__image',
            'contributor__activity__initiative',
            'contributor__activity__initiative__image',
        )
        if upcoming:
            queryset = queryset.filter(
                Q(start__gte=now())
                | Q(contributor__status__in=['new', 'accepted'])
                | Q(contributor__participant__slot__status__in=['new', 'running'])
            ).order_by("start")
        else:
            queryset = queryset.filter(
                start__lte=now(),
            ).exclude(
                contributor__participant__slot__status__in=['new', 'running']
            ).exclude(
                contributor__status__in=['new', 'accepted']
            ).order_by("-start")

        return queryset

    serializer_class = ContributionSerializer

    pagination_class = ContributionPagination
    permission_classes = (IsAuthenticated,)


class ActivityImage(ImageContentView):
    queryset = Activity.objects
    field = 'image'
    allowed_sizes = ActivityImageSerializer.sizes


class ActivityQrCode(RetrieveAPIView):

    queryset = Activity.objects

    def get(self, request, *args, **kwargs):
        notification_settings = NotificationPlatformSettings.load()
        if 'qrcode' not in notification_settings.share_options:
            return HttpResponseBadRequest('QR code sharing not enabled')
        activity = self.get_object()
        data = activity.get_absolute_url() + "?utm_source=qr_code"
        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_H,
            box_size=10,
            border=4,
        )
        qr.add_data(data)
        qr.make(fit=True)

        img = qr.make_image(fill_color="black", back_color="white").convert("RGB")

        try:
            settings = SitePlatformSettings.load()
            favicon = settings.favicon
            if favicon:
                try:
                    logo = Image.open(favicon.path)
                    qr_width, qr_height = img.size
                    logo_size = qr_width // 5
                    logo.thumbnail((logo_size, logo_size), Image.LANCZOS)

                    # Create a white background and paste the logo onto it
                    if logo.mode in ("RGBA", "LA"):
                        white_bg = Image.new("RGB", logo.size, (255, 255, 255))
                        white_bg.paste(logo, mask=logo.split()[-1])
                        logo = white_bg

                    xpos = (qr_width - logo.width) // 2
                    ypos = (qr_height - logo.height) // 2

                    img.paste(logo, (xpos, ypos))
                except UnidentifiedImageError:
                    pass
        except FileNotFoundError:
            pass

        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        buffer.seek(0)

        return HttpResponse(buffer, content_type="image/png")


class RelatedActivityImageList(JsonApiViewMixin, AutoPrefetchMixin, CreateAPIView):
    def get_queryset(self):
        return RelatedImage.objects.filter(
            content_type=ContentType.objects.get_for_model(Activity)
        )

    serializer_class = RelatedActivityImageSerializer

    related_permission_classes = {
        'content_object': [
            OneOf(ResourcePermission, ActivityOwnerPermission),
        ]
    }

    permission_classes = []


class RelatedActivityImageContent(ImageContentView):
    def get_queryset(self):
        return RelatedImage.objects.filter(
            content_type__in=[
                ContentType.objects.get_by_natural_key('time_based', 'dateactivity'),
                ContentType.objects.get_by_natural_key('time_based', 'periodactivity'),
                ContentType.objects.get_by_natural_key('funding', 'funding'),
                ContentType.objects.get_by_natural_key('assignments', 'assignment'),
                ContentType.objects.get_by_natural_key('events', 'event'),
                ContentType.objects.get_by_natural_key('deeds', 'deed'),
                ContentType.objects.get_by_natural_key('collect', 'collectactivity'),
            ]
        )

    field = 'image'
    allowed_sizes = RelatedActivityImageContentSerializer.sizes


class ActivityTransitionList(TransitionList):
    serializer_class = ActivityTransitionSerializer
    queryset = Activity.objects.all()


class InviteDetailView(JsonApiViewMixin, RetrieveAPIView):
    permission_classes = [TenantConditionalOpenClose]
    queryset = Invite.objects.all()

    serializer_class = InviteSerializer


class RelatedContributorListView(JsonApiViewMixin, ListAPIView):
    search_fields = ['user__first_name', 'user__last_name']
    filter_backends = [filters.SearchFilter]

    permission_classes = (
        OneOf(ResourcePermission, ResourceOwnerPermission),
    )

    def get_serializer_context(self, **kwargs):
        context = super().get_serializer_context(**kwargs)
        context['display_member_names'] = MemberPlatformSettings.load().display_member_names

        activity = Activity.objects.get(pk=self.kwargs['activity_id'])
        context['owners'] = [activity.owner]
        if activity.initiative:
            context['owners'] += list(activity.initiative.activity_managers.all())

        if self.request.user and self.request.user.is_authenticated and (
                self.request.user in context['owners'] or
                self.request.user.is_staff or
                self.request.user.is_superuser
        ):
            context['display_member_names'] = 'full_name'

        return context

    def get_queryset(self):
        if self.request.user.is_authenticated:
            if self.request.user.is_staff:
                queryset = self.queryset
            else:
                queryset = self.queryset.filter(
                    Q(user=self.request.user)
                    | Q(activity__owner=self.request.user)
                    | Q(activity__initiative__activity_manager=self.request.user)
                    | Q(status__in=("accepted", "succeeded", "scheduled"))
                ).order_by("-id")
        else:
            queryset = self.queryset.filter(
                status__in=("accepted", "succeeded", "scheduled")
            ).order_by("-id")

        status = self.request.query_params.get('filter[status]')
        if status:
            queryset = queryset.filter(status__in=status.split(","))

        my = self.request.query_params.get("filter[my]")
        if my:
            if self.request.user.is_authenticated:
                queryset = queryset.filter(user=self.request.user)
            else:
                queryset = queryset.none()

        return queryset.filter(
            activity_id=self.kwargs['activity_id']
        )


class ActivityQuestionList(JsonApiViewMixin, ListAPIView):
    model = ActivityQuestion
    serializer_class = ActivityQuestionSerializer

    permission_classes = (
        TenantConditionalOpenClose,
    )

    def get_queryset(self):
        return ActivityQuestion.objects.filter(
            activity_types__contains=self.kwargs['type']
        )


class ActivityAnswerList(JsonApiViewMixin, CreateAPIView):
    queryset = ActivityAnswer.objects.all()
    serializer_class = ActivityAnswerSerializer

    permission_classes = (
        TenantConditionalOpenClose,
    )

    related_permission_classes = {
        'activity': [
            OneOf(ResourcePermission, ActivityOwnerPermission),
        ]
    }


class ActivityMessageThrottle(UserRateThrottle):
    def allow_request(self, request, view):
        if request.user.is_superuser:
            return True
        return super().allow_request(request, view)


class ActivityMessageList(JsonApiViewMixin, CreateAPIView):
    queryset = ActivityMessage.objects.all()
    serializer_class = ActivityMessageSerializer

    permission_classes = (
        IsAuthenticated,
        ContactActivityManagerPermission
    )
    throttle_classes = [ActivityMessageThrottle]

    def perform_create(self, serializer):
        serializer.validated_data['sender'] = self.request.user
        super().perform_create(serializer)


class ActivityAnswerDetail(JsonApiViewMixin, RetrieveUpdateDestroyAPIView):
    queryset = ActivityAnswer.objects.all()
    serializer_class = ActivityAnswerSerializer

    permission_classes = (
        TenantConditionalOpenClose,
    )

    related_permission_classes = {
        'activity': [
            OneOf(ResourcePermission, ActivityOwnerPermission),
        ]
    }


class FileUploadAnswerDocumentView(PrivateFileView):
    max_age = 15 * 60  # 15 minutes
    relation = 'file'
    field = 'file'
    queryset = FileUploadAnswer.objects
    serializer_class = FileUploadAnswerDocumentSerializer
