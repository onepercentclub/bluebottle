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


class WebFingerOrganizationPageTestCase(BluebottleTestCase):
    def setUp(self):
        self.client = TestClient()
        self.platform_organization = OrganizationFactory.create()
        SitePlatformSettings.objects.create(organization=self.platform_organization)
        self.organization = OrganizationFactory.create(name='Buurtvereniging')
        self.url = reverse('webfinger')

        super().setUp()

    def get(self, resource):
        return self.client.get(self.url, {'resource': resource})

    def assertResolvesToOrganization(self, resource):
        response = self.get(resource)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.organization.refresh_from_db()
        actor = self.organization.activity_pub_model
        path = reverse("activity_pub:resource", args=('organization', actor.pk, ))
        actor_url = f'http://test.localhost{path}'

        self.assertEqual(
            response.json(),
            {
                'subject': f'acct:{self.organization.slug}@test.localhost',
                'aliases': [actor_url],
                'links': [{
                    'rel': 'self',
                    'type': "application/activity+json",
                    'href': actor_url
                }]
            }
        )
        return actor

    def test_organization_page(self):
        self.assertFalse(hasattr(self.organization, 'activity_pub_model'))
        self.assertResolvesToOrganization(f'http://test.localhost/organizations/{self.organization.pk}')

    def test_organization_page_with_slug(self):
        self.assertResolvesToOrganization(
            f'http://test.localhost/organizations/{self.organization.pk}/{self.organization.slug}'
        )

    def test_organization_page_trailing_slash(self):
        self.assertResolvesToOrganization(
            f'http://test.localhost/organizations/{self.organization.pk}/{self.organization.slug}/'
        )

    def test_organization_page_with_language(self):
        self.assertResolvesToOrganization(
            f'http://test.localhost/nl/organizations/{self.organization.pk}/{self.organization.slug}/activities/list'
        )

    def test_organization_page_reuses_actor(self):
        first = self.assertResolvesToOrganization(f'http://test.localhost/organizations/{self.organization.pk}')
        second = self.assertResolvesToOrganization(f'http://test.localhost/organizations/{self.organization.pk}/')
        self.assertEqual(first.pk, second.pk)

    def test_unknown_organization(self):
        response = self.get('http://test.localhost/organizations/999999')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_other_host(self):
        response = self.get(f'http://other.localhost/organizations/{self.organization.pk}')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_other_page(self):
        response = self.get(f'http://test.localhost/initiatives/{self.organization.pk}')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
