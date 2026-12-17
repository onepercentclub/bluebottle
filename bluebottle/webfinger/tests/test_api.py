from django.test import Client as TestClient
from django.urls import reverse

from rest_framework import status

from bluebottle.cms.models import SitePlatformSettings
from bluebottle.test.utils import BluebottleTestCase

from bluebottle.test.factory_models.organizations import OrganizationFactory


class WebFingerTestCase(BluebottleTestCase):
    def setUp(self):
        self.client = TestClient()
        self.organization = OrganizationFactory.create()
        self.settings = SitePlatformSettings.objects.create(
            organization=self.organization
        )
        self.url = reverse('webfinger')

        super().setUp()

    def test_get_default_organization(self):
        response = self.client.get(f'{self.url}?resource=http://test.localhost/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        path = reverse(
            "activity_pub:resource",
            args=('organization', self.organization.activity_pub_model.pk, )
        )
        organization_url = f'http://test.localhost{path}'

        self.assertEqual(
            response.json(),
            {
                'subject': f'acct:{self.organization.slug}@test.localhost',
                'aliases': [organization_url],
                'links': [{
                    'rel': 'self',
                    'type': "application/activity+json",
                    'href': organization_url
                }]
            }
        )

    def test_get_other_organization(self):
        other = OrganizationFactory.create()
        response = self.client.get(
            self.url, {'resource': f'http://test.localhost/en/organizations/{other.pk}/{other.slug}/activities/list'}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        other.refresh_from_db()
        path = reverse(
            "activity_pub:resource",
            args=('organization', other.activity_pub_model.pk, )
        )
        organization_url = f'http://test.localhost{path}'

        self.assertEqual(
            response.json(),
            {
                'subject': f'acct:{other.slug}@test.localhost',
                'aliases': [organization_url],
                'links': [{
                    'rel': 'self',
                    'type': "application/activity+json",
                    'href': organization_url
                }]
            }
        )

    def test_get_unknown_organization(self):
        response = self.client.get(
            self.url, {'resource': 'http://test.localhost/en/organizations/0/unknown/activities/list'}
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_get_organization_other_host(self):
        other = OrganizationFactory.create()
        response = self.client.get(
            self.url, {'resource': f'http://example.com/en/organizations/{other.pk}/{other.slug}/activities/list'}
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
