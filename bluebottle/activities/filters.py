import logging
from datetime import datetime, date

import dateutil
from django.utils.timezone import now
from django.utils.translation import gettext_lazy as _
from django_tools.middlewares.ThreadLocal import get_current_request, get_current_user
from elasticsearch_dsl import Facet, Q, TermsFacet
from elasticsearch_dsl.aggs import A
from elasticsearch_dsl.query import (
    GeoDistance,
    MatchAll,
    MatchNone,
    Nested,
    Range,
    Exists,
    Term,
    Bool,
    Terms,
)
from pytz import UTC
from rest_framework.exceptions import ValidationError

from bluebottle.activities.documents import activity
from bluebottle.categories.models import Category
from bluebottle.geo.models import Country, Location, Place
from bluebottle.initiatives.models import InitiativePlatformSettings, Theme
from bluebottle.offices.models import OfficeRegion, OfficeSubRegion
from bluebottle.organizations.models import Organization, OrganizationMember
from bluebottle.segments.models import SegmentType
from bluebottle.time_based.models import Skill
from bluebottle.utils.filters import (
    FACET_LIMIT,
    ElasticSearchFilter,
    ModelFacet,
    Search,
    SegmentFacet,
)

logger = logging.getLogger(__name__)


def get_place(place_id):
    if not place_id or not str(place_id).isdigit():
        return None
    try:
        return Place.objects.filter(pk=place_id).first()
    except (TypeError, ValueError):
        return None


class DistanceFacet(Facet):
    def get_aggregation(self):
        return A("filter", filter=MatchAll())

    def get_values(self, data, filter_values):
        return []

    def get_value_filter(self, filter_value):
        request = get_current_request()

        place_id = request.GET.get("place")
        place = get_place(place_id)
        if place and place.position and filter_value:
            geo_filter = GeoDistance(
                _expand__to_dot=False,
                distance=filter_value,
                position={
                    "lat": float(place.position[1]),
                    "lon": float(place.position[0]),
                },
            )
            return geo_filter | Term(is_online=True)


class OfficeRestrictionFacet(Facet):
    def get_aggregation(self):
        return A("filter", filter=MatchAll())

    def get_values(self, data, filter_values):
        return []

    def get_value_filter(self, filter_value):
        user = get_current_user()
        if filter_value == "0" or not user.is_authenticated or not user.location:
            return
        office = user.location
        query = Term(office_restriction__restriction="all") | (
            Term(office_restriction__office=office.id)
            & Term(office_restriction__restriction="office")
        )

        if office.subregion:
            query = query | (
                Term(office_restriction__subregion=office.subregion.id)
                & Term(office_restriction__restriction="office_subregion")
            )

            if office.subregion.region:
                query = query | (
                    Term(office_restriction__region=office.subregion.region.id)
                    & Term(office_restriction__restriction="office_region")
                )

        return Nested(path="office_restriction", query=query)


class UpcomingFacet(Facet):
    agg_type = "terms"

    def get_aggregation(self):
        return A("filter", filter=MatchAll())

    def get_values(self, data, filter_values):
        return []

    def add_filter(self, filter_values):
        if filter_values == ["1"]:
            settings = InitiativePlatformSettings.load()
            statuses = ["open", "running"]
            if settings.include_full_activities:
                statuses.append("full")
                statuses.append("registration_closed")
            return Terms(status=statuses)
        if filter_values == ["0"]:
            return Terms(status=["succeeded", "partially_funded", "refunded"])


class DraftFacet(Facet):
    agg_type = "terms"

    def get_aggregation(self):
        return A("filter", filter=MatchAll())

    def get_values(self, data, filter_values):
        return []

    def add_filter(self, filter_values):
        if filter_values == ["1"]:
            statuses = ["draft", "needs_work"]
            return Terms(status=statuses)


class BooleanFacet(Facet):
    agg_type = "terms"

    def __init__(self, metric=None, metric_sort="desc", labels=None, **kwargs):
        self.labels = labels or {"1": _("Yes"), "0": _("No")}

        super().__init__(metric, metric_sort, **kwargs)

    def get_value(self, bucket):
        return (self.labels[str(bucket["key"])], 1 if bucket["key"] else 0)

    def get_values(self, data, filter_values):
        result = super().get_values(data, filter_values)
        if not len(result) and len(filter_values):
            result.append(((self.labels[filter_values[0]], filter_values[0]), 0, True))

        return result

    def add_filter(self, filter_values):
        if filter_values == ["0"]:
            filter_values = [False]
        if filter_values == ["1"]:
            filter_values = [True]
        if filter_values:
            return Terms(**{self._params["field"]: filter_values})

    def is_filtered(self, key, filter_values):
        """
        Is a filter active on the given key.
        """
        return str(key[-1]) in filter_values


class LocalFacet(BooleanFacet):
    def __init__(self, *args, **kwargs):
        labels = {'1': _("Local activities"), '0': _("Remote activities")}
        super().__init__(*args, labels=labels, **kwargs)


class TeamActivityFacet(BooleanFacet):
    def __init__(self, *args, **kwargs):
        labels = {"teams": _("With your team"), "individuals": _("As an individual")}
        super().__init__(*args, labels=labels, **kwargs)

    def get_value(self, bucket):
        return (self.labels[bucket["key"]], bucket["key"])


class MatchingFacet(BooleanFacet):
    def add_filter(self, filter_values):
        user = get_current_user()

        settings = InitiativePlatformSettings.load()
        statuses = ["open", "running"]
        if settings.include_full_activities:
            statuses.append("full")
            statuses.append("registration_closed")

        filters = Terms(status=statuses)

        if not user.is_authenticated:
            return filters

        if user.location:
            office = user.location
            office_filter = Term(office_restriction__restriction="all") | (
                Term(office_restriction__office=office.id)
                & Term(office_restriction__restriction="office")
            )

            if office.subregion:
                office_filter = office_filter | (
                    Term(office_restriction__subregion=office.subregion.id)
                    & Term(office_restriction__restriction="office_subregion")
                )

                if office.subregion.region:
                    office_filter = office_filter | (
                        Term(office_restriction__region=office.subregion.region.id)
                        & Term(office_restriction__restriction="office_region")
                    )
            filters = filters & Nested(path="office_restriction", query=office_filter)

        if (
            user.search_distance and
            user.place and
            user.place.position and
            not user.any_search_distance
        ):
            place = user.place
            if user.exclude_online:
                distance_filter = GeoDistance(
                    _expand__to_dot=False,
                    distance=user.search_distance,
                    position={
                        "lat": float(place.position[1]),
                        "lon": float(place.position[0]),
                    },
                )
            else:
                distance_filter = GeoDistance(
                    _expand__to_dot=False,
                    distance=user.search_distance,
                    position={
                        "lat": float(place.position[1]),
                        "lon": float(place.position[0]),
                    },
                ) | Term(is_online=True)

            filters = filters & distance_filter

        return filters


class ManagingFacet(Facet):
    agg_type = "terms"
    user_field = "manager"

    def get_aggregation(self):
        return A("filter", filter=MatchAll())

    def get_values(self, data, filter_values):
        return A("filter", filter=MatchNone())

    def add_filter(self, filter_values):
        if filter_values == ["1"]:
            user = get_current_user()

            if not user.is_authenticated:
                return MatchNone()

            organizations = [
                str(pk) for pk in OrganizationMember.objects.filter(
                    member=user
                ).values_list('organization_id', flat=True)
            ]
            if organizations:
                return Bool(
                    should=[
                        Term(**{self.user_field: user.id}),
                        Nested(
                            path="organization",
                            query=Terms(organization__id=organizations),
                        ),
                    ],
                    minimum_should_match=1,
                )

            return Term(**{self.user_field: user.id})


class ReviewingFacet(Facet):
    agg_type = "terms"

    def get_aggregation(self):
        return A("filter", filter=MatchAll())

    def get_values(self, data, filter_values):
        return A("filter", filter=MatchNone())

    def add_filter(self, filter_values):
        if filter_values == ["1"]:
            user = get_current_user()

            if not user.is_authenticated:
                return MatchNone()

            if user.has_perm('activities.api_review_activity'):

                must_filters = [~Term(activity_type='grantapplication')]

                subregions = getattr(user, "subregion_manager", None)
                if subregions:
                    subregion_ids = list(subregions.values_list("id", flat=True))
                    if subregion_ids:
                        must_filters.append(
                            Nested(
                                path="office_subregion",
                                query=Terms(**{"office_subregion__id": subregion_ids})
                            )
                        )
                offices = getattr(user, "office_manager", None)
                if offices:
                    office_ids = list(offices.values_list("id", flat=True))
                    if office_ids:
                        must_filters.append(
                            Nested(
                                path="office",
                                query=Terms(**{"office__id": office_ids})
                            )
                        )

                segments = getattr(user, "segment_manager", None)
                if segments and segments.exists():
                    segment_ids = list(segments.values_list("id", flat=True))
                    if segment_ids:
                        must_filters.append(
                            Nested(
                                path="segments",
                                query=Terms(**{"segments__id": segment_ids})
                            )
                        )
                return Bool(must=must_filters)

            return MatchNone()


class StatusFacet(Facet):
    agg_type = "terms"

    def get_aggregation(self):
        return A("filter", filter=MatchAll())

    def get_values(self, data, filter_values):
        return A("filter", filter=MatchNone())

    def add_filter(self, filter_values):
        if filter_values == ["draft"]:
            return Terms(status=["draft", "needs_work", "submitted"])
        if filter_values == ["submitted"]:
            return Terms(status=["submitted"])
        if filter_values == ["needs_work"]:
            return Terms(status=["needs_work"])
        if filter_values == ["open"]:
            return Terms(
                status=[
                    "open",
                    "running",
                    "full",
                    "registration_closed",
                    "on_hold",
                    "granted",
                    "processing_payout",
                ]
            )
        if filter_values == ["succeeded"]:
            return Terms(status=["succeeded", "partially_funded"])
        if filter_values == ["failed"]:
            return Terms(
                status=["refunded", "rejected", "expired", "failed", "cancelled"]
            )
        return MatchNone()


class InitiativeFacet(TermsFacet):
    def __init__(self, **kwargs):
        super().__init__(field="owner", **kwargs)

    def add_filter(self, filter_values):
        initiative_filter = Nested(
            path="initiative", query=(Terms(initiative__id=filter_values))
        )
        open_filter = Terms(
            status=[
                "succeeded",
                "open",
                "full",
                "registration_closed",
                "partially_funded",
            ]
        )
        user = get_current_user()
        if user.is_authenticated:
            return (
                initiative_filter
                & (Term(manager=user.id) | open_filter)
                & ~Terms(status=["deleted"])
            )
        return initiative_filter & open_filter


class ActivityDateRangeFacet(Facet):
    def get_aggregation(self):
        return A("filter", filter=MatchAll())

    def get_values(self, data, filter_values):
        return []

    def parse_bound(self, value):
        value = value.strip()
        if not value:
            return None
        try:
            return dateutil.parser.parse(value)
        except (ValueError, OverflowError):
            raise ValidationError(
                {"filter[date]": _("Enter a date range as two ISO-8601 datetimes separated by a comma.")}
            )

    def get_value_filter(self, filter_value):
        bounds = filter_value.split(",")
        if len(bounds) != 2:
            raise ValidationError(
                {"filter[date]": _("Enter a date range as two ISO-8601 datetimes separated by a comma.")}
            )

        start, end = (self.parse_bound(bound) for bound in bounds)

        if start is None and end is None:
            return MatchAll()

        if start and start.astimezone(UTC) >= now():
            duration = {}
            if start:
                duration["gte"] = start
            if end:
                duration["lt"] = end
            return Range(_expand__to_dot=False, **{"duration": duration})

        dates = {}
        if start:
            dates["gt"] = start
        if end:
            dates["lt"] = end
        return Q("nested", path="dates", query=Q("range", **{"dates.end": dates}))


class UntranslatedModelFacet(ModelFacet):
    @property
    def filter(self):
        return MatchAll()


class OrganizationFacet(ModelFacet):
    """
    Match activities where the organization is either the organization
    or the host organization of the activity.
    """

    paths = ("organization", "host_organization")
    max_id = 2**63 - 1

    def __init__(self):
        super().__init__("organization", Organization)

    def get_aggregation(self):
        # Per organisation, the "organization" path also counts the activities that have
        # that same organisation as host, so they are not counted twice below.
        host_aggregation = A(
            "reverse_nested",
            aggs={
                "host": A(
                    "nested",
                    path="host_organization",
                    aggs={
                        "ids": A(
                            "terms", size=FACET_LIMIT, field="host_organization.id"
                        )
                    },
                )
            },
        )

        return A(
            "filter",
            filter=MatchAll(),
            aggs={
                path: A(
                    "nested",
                    path=path,
                    aggs={
                        "inner": A(
                            "terms",
                            size=FACET_LIMIT,
                            field=f"{path}.id",
                            aggs={"activity": host_aggregation}
                            if path == "organization"
                            else {},
                        )
                    },
                )
                for path in self.paths
            },
        )

    def get_values(self, data, filter_values):
        counts = {}
        for bucket in data.organization.inner.buckets:
            key = str(bucket.key)
            both = sum(
                host.doc_count
                for host in bucket.activity.host.ids.buckets
                if str(host.key) == key
            )
            counts[key] = bucket.doc_count - both

        for bucket in data.host_organization.inner.buckets:
            key = str(bucket.key)
            counts[key] = counts.get(key, 0) + bucket.doc_count

        for value in self.valid_ids(filter_values):
            counts.setdefault(value, 0)

        models = Organization.objects.in_bulk([int(key) for key in counts])

        return [
            ((models[int(key)].name, key), count, key in filter_values)
            for key, count in sorted(
                counts.items(), key=lambda item: (-item[1], int(item[0]))
            )
            if int(key) in models
        ]

    def valid_ids(self, filter_values):
        # host_organization.id is a long field, so anything that is not a plain
        # integer within range would make Elasticsearch reject the whole request.
        return [
            value for value in filter_values
            if value.isascii() and value.isdigit() and int(value) <= self.max_id
        ]

    def add_filter(self, filter_values):
        if filter_values:
            ids = self.valid_ids(filter_values)
            if not ids:
                return MatchNone()

            return Bool(
                should=[
                    Nested(path=path, query=Terms(**{f"{path}.id": ids}))
                    for path in self.paths
                ],
                minimum_should_match=1,
            )


class ActivitySearch(Search):
    doc_types = [activity]

    sorting = {
        "date": ["dates.start"],
        "created": ["created"],
        # Keep the key. Search.sort replaces an unknown sort with the date sort
        # before this class applies the geo sort. "dates.start" is a real field;
        # a bare "distance" sort is what Elasticsearch rejects.
        "distance": ["dates.start"],
    }
    default_sort = "date"

    fields = [
        (None, ("title^3", "description^2")),
        ("initiative", ("title^2", "story", "pitch")),
        ("slots", ("title",)),
    ]

    facets = {
        "initiative.id": InitiativeFacet(),
        "organization": OrganizationFacet(),
        "upcoming": UpcomingFacet(),
        "draft": DraftFacet(),
        "activity-type": TermsFacet(field="activity_type", min_doc_count=0),
        "status": TermsFacet(field="status"),
        "platform": TermsFacet(field="platform"),
        "matching": MatchingFacet(field="matching"),
        "highlight": BooleanFacet(field="highlight"),
        "distance": DistanceFacet(),
        "office_restriction": OfficeRestrictionFacet(),
        "is_online": BooleanFacet(
            field="is_online", labels={"0": _("In-person"), "1": _("Online/remote")}
        ),
        "is_local": LocalFacet(field='is_local'),
        "team_activity": TeamActivityFacet(field="team_activity"),
        "date": ActivityDateRangeFacet(),
        "office": UntranslatedModelFacet("office", Location),
        "office_subregion": UntranslatedModelFacet("office_subregion", OfficeSubRegion),
        "office_region": UntranslatedModelFacet("office_region", OfficeRegion),
    }

    possible_facets = {
        "status": StatusFacet(),
        "managing": ManagingFacet(),
        "reviewing": ReviewingFacet(),
        "category": ModelFacet("categories", Category, "title"),
        "skill": ModelFacet("expertise", Skill),
        "country": ModelFacet("country", Country),
        "theme": ModelFacet("theme", Theme),
    }

    def parse_bound(self, value):
        value = value.strip()
        if not value:
            return None
        try:
            return dateutil.parser.parse(value)
        except (ValueError, OverflowError):
            raise ValidationError(
                {"filter[date]": _("Enter a date range as two ISO-8601 datetimes separated by a comma.")}
            )

    def sort(self, search):
        search = super().sort(search)

        if self._sort == "-created":
            search = search.sort(
                {
                    "created": {
                        "order": "desc",
                    }
                }
            )
            return search

        if self._sort == "distance":
            request = get_current_request()
            place_id = request.GET.get("place")
            place = get_place(place_id)
            position = place.position if place and place.position else None

            if not position:
                logger.warning(
                    'Could not resolve an origin for the distance sort on %s: '
                    'place %r is missing or has no position',
                    request.get_host(),
                    place_id,
                )

            if position:
                geo_sort = {
                    "_geo_distance": {
                        "position": {
                            "lat": float(position[1]),
                            "lon": float(position[0]),
                        },
                        "order": "asc",
                        "distance_type": "arc",
                    }
                }
                search = search.sort({"is_online": {"order": "desc"}}, geo_sort)
            else:
                search = search.sort(
                    {"is_online": {"order": "desc"}},
                    self._date_sort(),
                )

            return search

        if self._sort == "start":
            # Used for activity tab in initiatives
            start = now()
            end = datetime.max

            search = search.sort(
                {
                    "dates.end": {
                        "order": "asc",
                        "mode": "min",
                        "nested": {
                            "path": "dates",
                            "filter": (
                                Range(**{"dates.end": {"lte": end}})
                                & Range(**{"dates.end": {"gte": start}})
                            ),
                        },
                    }
                }
            )
            return search

        if self._sort == "date" or not self._sort:
            search = search.sort(self._date_sort())
            return search

        return search

    def _date_sort(self):
        if (
            "upcoming" in self.filter_values
            and self.filter_values["upcoming"][0] == "1"
        ):
            start = now()
            end = date.max

            if "date" in self.filter_values:
                bounds = self.filter_values["date"][0].split(",")
                if len(bounds) != 2:
                    raise ValidationError(
                        {"filter[date]": _("Enter a date range as two ISO-8601 datetimes separated by a comma.")}
                    )

                start, end = (self.parse_bound(bound) for bound in bounds)

            return {
                "dates.end": {
                    "order": "asc",
                    "missing": "_last",
                    "nested": {
                        "path": "dates",
                        "filter": (
                            Range(**{"dates.end": {"lte": end}}) &
                            (
                                Range(**{"dates.end": {"gte": start}}) |
                                Bool(must_not=Exists(field='dates.end'))
                            )
                        ),
                    },
                },
            }

        start = datetime.min
        end = now()

        if "date" in self.filter_values:
            bounds = self.filter_values["date"][0].split(",")
            if len(bounds) != 2:
                raise ValidationError(
                    {"filter[date]": _("Enter a date range as two ISO-8601 datetimes separated by a comma.")}
                )

            start, end = (self.parse_bound(bound) for bound in bounds)

        return {
            "dates.end": {
                "order": "desc",
                "mode": "max",
                "missing": "_last",
                "nested": {
                    "path": "dates",
                    "filter": (
                        Range(**{"dates.end": {"lte": end}})
                        & Range(**{"dates.end": {"gte": start}})
                    ),
                },
            }
        }

    def __new__(cls, *args, **kwargs):
        settings = InitiativePlatformSettings.load()

        # Create new instance with existing search filters from settings
        result = super().__new__(
            cls, enabled_filters=settings.search_filters_activities.distinct().all()
        )

        # get filters from the request
        filters = args[1] if len(args) > 1 and isinstance(args[1], dict) else {}

        # Temporarily add possible facets if they're in the request filters
        for facet_name, facet in cls.possible_facets.items():
            if facet_name in filters:
                result.facets[facet_name] = facet

        # Add segment facets
        for segment_type in SegmentType.objects.all():
            result.facets[f"segment.{segment_type.slug}"] = SegmentFacet(segment_type)

        return result

    def query(self, search, query):
        search = super().query(search, query)
        search = search.filter(Term(archived=False))
        if not self.user.is_staff:
            segment_filters = [
                ~Nested(path="segments", query=(Term(segments__closed=True))),
                Nested(
                    path="segments",
                    query=(
                        Terms(
                            segments__id=(
                                [
                                    segment.id
                                    for segment in self.user.segments.filter(
                                        closed=True
                                    )
                                ]
                                if self.user.is_authenticated
                                else []
                            )
                        )
                    ),
                )
            ]

            if self.user.is_authenticated:
                segment_filters.append(
                    Term(manager=self.user.pk)
                )

            search = search.filter(Bool(should=segment_filters))

        if "initiative.id" not in self._filters and "status" not in self._filters:
            search = search.filter(
                Terms(
                    status=[
                        "succeeded",
                        "open",
                        "full",
                        "registration_closed",
                        "partially_funded",
                        "refunded",
                    ]
                )
            )

        return search


class ActivitySearchFilter(ElasticSearchFilter):
    index = activity
    search_class = ActivitySearch
