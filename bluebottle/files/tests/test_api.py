from builtins import str
import json

from django.urls import reverse
from django.test import TestCase

from bluebottle.files.models import Image, Document
from bluebottle.files.tests.factories import ImageFactory
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.utils import JSONAPITestClient


class FileListAPITestCase(TestCase):
    def setUp(self):
        self.client = JSONAPITestClient()
        self.owner = BlueBottleUserFactory.create()
        self.image_url = reverse('image-list')
        self.document_url = reverse('document-list')
        self.image_path = './bluebottle/files/tests/files/test-image.png'
        self.document_path = './bluebottle/files/tests/files/test.rtf'
        self.html_file_path = './bluebottle/files/tests/files/test.html'

        super(FileListAPITestCase, self).setUp()

    def test_create_document(self):
        with open(self.document_path) as test_file:
            response = self.client.post(
                self.document_url,
                test_file.read(),
                content_type="text/rtf",
                HTTP_CONTENT_DISPOSITION='attachment; filename="test.rtf"',
                user=self.owner
            )

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)
        self.assertEqual(data['data']['type'], 'documents')
        self.assertEqual(data['data']['relationships']['owner']['data']['id'], str(self.owner.pk))

        file_field = Document.objects.get(pk=data['data']['id'])
        self.assertTrue(file_field.file.name.endswith(data['data']['meta']['filename']))

    def test_create_html_file(self):
        with open(self.html_file_path) as test_file:
            response = self.client.post(
                self.document_url,
                test_file.read(),
                content_type="text/html",
                HTTP_CONTENT_DISPOSITION='attachment; filename="test.html"',
                user=self.owner
            )

        self.assertEqual(response.status_code, 400)

    def test_create_image(self):
        with open(self.image_path, 'rb') as test_file:
            response = self.client.post(
                self.image_url,
                test_file.read(),
                content_type="image/png",
                HTTP_CONTENT_DISPOSITION='attachment; filename="filename.png"',
                user=self.owner
            )

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)

        file_field = Image.objects.get(pk=data['data']['id'])

        self.assertEqual(data['data']['type'], 'images')
        self.assertEqual(data['data']['relationships']['owner']['data']['id'], str(self.owner.pk))
        self.assertTrue(file_field.file.name.startswith("files/filename"))

    def test_create_image_long_file_name(self):
        with open(self.image_path, 'rb') as test_file:
            filename = "some-really-long-file-name-with-over-50-characters-so-that-it-does-not-fit.png"
            response = self.client.post(
                self.image_url,
                test_file.read(),
                content_type="image/png",
                HTTP_CONTENT_DISPOSITION=f'attachment; filename="{filename}"',
                user=self.owner
            )

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)

        file_field = Image.objects.get(pk=data['data']['id'])

        self.assertEqual(data['data']['type'], 'images')
        self.assertEqual(data['data']['relationships']['owner']['data']['id'], str(self.owner.pk))
        self.assertTrue(file_field.file.name.startswith(f'files/{filename[:50]}'))

    def test_create_image_anonymous(self):
        with open(self.image_path, 'rb') as test_file:
            response = self.client.post(
                self.image_url,
                test_file.read(),
                content_type="image/png",
                HTTP_CONTENT_DISPOSITION='attachment; filename="filename.png"',
            )

        self.assertEqual(response.status_code, 401)

    def test_create_image_spoofed_mime_type(self):
        with open(self.html_file_path, 'rb') as test_file:
            response = self.client.post(
                self.image_url,
                test_file.read(),
                content_type="image/png",
                HTTP_CONTENT_DISPOSITION='attachment; filename="filename.png"',
                user=self.owner
            )

        self.assertEqual(response.status_code, 400)

    def test_create_image_non_image_mime(self):
        response = self.client.post(
            self.image_url,
            '<html><body></body></html>',
            content_type="text/html",
            HTTP_CONTENT_DISPOSITION='attachment; filename="base.html"',
            user=self.owner
        )

        self.assertEqual(response.status_code, 400)


class ImageDetailAPITestCase(TestCase):
    def setUp(self):
        self.client = JSONAPITestClient()
        self.owner = BlueBottleUserFactory.create()
        self.image = ImageFactory.create(owner=self.owner)
        self.url = reverse('image-detail', args=(self.image.pk,))

    def test_links_change_with_cropbox(self):
        response = self.client.get(self.url, user=self.owner)
        before = response.json()['data']['attributes']['links']['cover']

        response = self.client.patch(
            self.url,
            {
                'data': {
                    'type': 'images',
                    'id': str(self.image.pk),
                    'attributes': {'cropbox': '0,0,10,10'},
                }
            },
            user=self.owner,
        )
        self.assertEqual(response.status_code, 200)

        after = response.json()['data']['attributes']['links']['cover']
        self.assertNotEqual(before, after)

        response = self.client.get(self.url, user=self.owner)
        self.assertEqual(response.json()['data']['attributes']['links']['cover'], after)
