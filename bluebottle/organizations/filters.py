import logging

from bluebottle.organizations.documents import organization
from bluebottle.utils.filters import (
    ElasticSearchFilter,
    Search,
)
from elasticsearch_dsl.query import Bool, Term

logger = logging.getLogger(__name__)


class OrganizationSearch(Search):
    doc_types = [organization]

    sorting = {
        "name": ["name_keyword"],
        "-name": ["-name_keyword"],
        "created": ["created"],
        "-created": ["-created"],
    }
    default_sort = "name"

    fields = [
        (None, ("name^3", "slogan^2", "story^1")),
    ]

    facets = {}
    possible_facets = {}

    def sort(self, search):
        if not self._sort and self._query:
            return search.sort("name_keyword")
        return super().sort(search)

    def search(self):
        return super().search().filter(Bool(must_not=[Term(archived=True)]))


class OrganizationSearchFilter(ElasticSearchFilter):
    index = organization
    search_class = OrganizationSearch
