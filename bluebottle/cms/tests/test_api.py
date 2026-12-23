import json
from builtins import range
from builtins import str

from django.contrib.auth.models import Permission, Group
from django.core.files.base import File
from django.urls import reverse
from django.utils.timezone import now
from fluent_contents.models import Placeholder
from fluent_contents.plugins.rawhtml.models import RawHtmlItem
from fluent_contents.plugins.text.models import TextItem

from bluebottle.cms.models import (
    QuotesContent, PeopleContent, PollContent,
    HomePage, SlidesContent, SitePlatformSettings,
    LinksContent, StepsContent, HomepageStatisticsContent, LogosContent,
    CategoriesContent, PlainTextItem, ImagePlainTextItem, ImageItem
)
from bluebottle.cms.utils.color_contrast import contrast_ratio, mix_with_white, passes_aa
from bluebottle.contentplugins.models import PictureItem
from bluebottle.initiatives.tests.test_api import get_include
from bluebottle.members.models import MemberPlatformSettings
from bluebottle.pages.models import DocumentItem, ImageTextItem, PlatformPage
from bluebottle.statistics.tests.factories import ManualStatisticFactory
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.categories import CategoryFactory
from bluebottle.test.factory_models.cms import (
    HomePageFactory, StepFactory,
    SlideFactory
)
from bluebottle.test.factory_models.news import NewsItemFactory
from bluebottle.test.factory_models.pages import PageFactory, PlatformPageFactory
from bluebottle.test.utils import BluebottleTestCase, APITestCase
from bluebottle.voting.models import Poll
from bluebottle.voting.tests.factories import PollOptionFactory, PollVoteFactory


class PageAdminUrlApiTestsMixin(object):
    admin_change_url_name = None

    def _page_meta(self, user=None):
        extra = {}
        if user:
            extra['HTTP_AUTHORIZATION'] = "JWT {0}".format(user.get_jwt_token())
        response = self.client.get(self.url, **extra)
        self.assertEqual(response.status_code, 200)
        return response.json()['data'].get('meta') or {}

    def test_admin_url_anonymous(self):
        self.assertFalse(self._page_meta().get('admin-url'))

    def test_admin_url_regular_user(self):
        user = BlueBottleUserFactory.create()
        self.assertFalse(self._page_meta(user).get('admin-url'))

    def test_admin_url_staff(self):
        staff = BlueBottleUserFactory.create(is_staff=True)
        expected = reverse(self.admin_change_url_name, args=(self.page.pk,))
        self.assertEqual(self._page_meta(staff).get('admin-url'), expected)

    def test_admin_url_superuser(self):
        admin = BlueBottleUserFactory.create(is_superuser=True)
        expected = reverse(self.admin_change_url_name, args=(self.page.pk,))
        self.assertEqual(self._page_meta(admin).get('admin-url'), expected)


class NewsItemTestCase(BluebottleTestCase):
    """
    Test the news cms endpoint.
    """

    def setUp(self):
        super(NewsItemTestCase, self).setUp()
        self.init_projects()
        self.news_item = NewsItemFactory.create(slug='new-news', language='en')
        self.placeholder = self.news_item.contents
        self.url = reverse('news-detail', args=(self.news_item.slug, ))

    def test_news_item(self):
        html = RawHtmlItem.objects.create_for_placeholder(
            self.placeholder,
            html='<p>Test content</p>'
        )
        self.assertEqual(self.news_item.language, 'en')
        self.assertEqual(self.news_item.status, 'published')
        self.assertGreaterEqual(now(), self.news_item.publication_date)
        self.assertEqual(html.language_code, 'en')

        response = self.client.get(self.url, HTTP_ACCEPT_LANGUAGE='en')
        self.assertEqual(response.status_code, 200)
        data = response.json()['data']
        self.assertEqual(data['attributes']['title'], self.news_item.title)
        self.assertEqual(
            data['relationships']['author']['data']['id'], str(self.news_item.author.pk)
        )
        self.assertTrue(data['attributes']['main-image'].startswith('/media/cache'))
        self.assertEqual(
            data['relationships']['blocks']['data'][0]['type'], 'pages/blocks/raw-html'
        )


class CMSOpenClosedPlatformTestsMixin(object):
    """
    CMS endpoints should be readable on open platforms. On closed platforms
    only logged in users are allowed to read them.

    Subclasses set `self.url` in `setUp`.
    """

    def setUp(self):
        super().setUp()
        self.user = BlueBottleUserFactory.create()

    def get(self, user=None):
        extra = {'HTTP_ACCEPT_LANGUAGE': 'en'}
        if user:
            extra['HTTP_AUTHORIZATION'] = "JWT {0}".format(user.get_jwt_token())
        return self.client.get(self.url, **extra)

    def close_platform(self):
        settings = MemberPlatformSettings.load()
        settings.closed = True
        settings.save()

    def test_open_anonymous(self):
        self.assertEqual(self.get().status_code, 200)

    def test_open_user(self):
        self.assertEqual(self.get(self.user).status_code, 200)

    def test_closed_anonymous(self):
        self.close_platform()
        self.assertEqual(self.get().status_code, 401)

    def test_closed_user(self):
        self.close_platform()
        self.assertEqual(self.get(self.user).status_code, 200)


class NewsListOpenClosedPlatformTestCase(CMSOpenClosedPlatformTestsMixin, BluebottleTestCase):
    def setUp(self):
        super().setUp()
        NewsItemFactory.create(language='en')
        self.url = reverse('news-list')


class NewsDetailOpenClosedPlatformTestCase(CMSOpenClosedPlatformTestsMixin, BluebottleTestCase):
    def setUp(self):
        super().setUp()
        news_item = NewsItemFactory.create(language='en', slug='some-news')
        self.url = reverse('news-detail', args=(news_item.slug, ))


class PageOpenClosedPlatformTestCase(CMSOpenClosedPlatformTestsMixin, BluebottleTestCase):
    def setUp(self):
        super().setUp()
        page = PageFactory.create(language='en', slug='about')
        self.url = reverse('page-detail', args=(page.slug, ))


class HomeOpenClosedPlatformTestCase(CMSOpenClosedPlatformTestsMixin, BluebottleTestCase):
    def setUp(self):
        super().setUp()
        HomePage.objects.all().delete()
        HomePageFactory(pk=1)
        self.url = reverse('home-detail')


class HomeTestCase(APITestCase):
    """
    Integration tests for the Home API.
    """
    model = HomePage

    def setUp(self):
        super().setUp()
        HomePage.objects.all().delete()
        self.page = HomePageFactory(pk=1)
        # Create placeholder for this page/slot so serializer's page.content uses the same one
        self.placeholder = Placeholder.objects.create_for_object(self.page, slot='content')
        self.url = reverse('home-detail')

    def test_stats(self):
        stat = HomepageStatisticsContent.objects.create_for_placeholder(self.placeholder)
        ManualStatisticFactory.create(name='Trees planted', value=250, icon='trees')

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()['data']['relationships']['blocks']['data'][0],
            {'id': str(stat.pk), 'type': 'pages/blocks/stats'}
        )

        stats_block = get_include(response, 'pages/blocks/stats')
        self.assertEqual(
            stats_block['attributes']['links']['all'],
            '/api/statistics/list?filter[type]=all'
        )

    def test_stats_with_year(self):
        block = HomepageStatisticsContent.objects.create_for_placeholder(self.placeholder)
        block.year = '2023'
        block.save()
        ManualStatisticFactory.create(name='Trees planted', value=250, icon='trees')

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.json()['data']['relationships']['blocks']['data'][0],
            {'id': str(block.pk), 'type': 'pages/blocks/stats'}
        )

        stats_block = get_include(response, 'pages/blocks/stats')
        self.assertEqual(
            stats_block['attributes']['links']['all'],
            '/api/statistics/list?filter[type]=all&filter[year]=2023'
        )

    def test_steps(self):
        block = StepsContent.objects.create_for_placeholder(self.placeholder)
        block.action_text = 'Here you go'
        block.save()
        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as f:
            image = File(f)

            for i in range(0, 4):
                StepFactory.create(
                    block=block,
                    header='test header',
                    text='<a href="http://example.com">link</a>',
                    image=image
                )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()['data']['relationships']['blocks']['data'][0],
            {'id': str(block.pk), 'type': 'pages/blocks/steps'}
        )

        step_block = get_include(response, 'pages/blocks/steps')
        self.assertEqual(step_block['attributes']['action-text'], 'Here you go')

        step = get_include(response, 'pages/blocks/steps/steps')
        self.assertEqual(step['attributes']['header'], 'test header')
        self.assertEqual(step['attributes']['text'], '<a href="http://example.com">link</a>')

    def test_steps_unsafe(self):
        block = StepsContent.objects.create_for_placeholder(self.placeholder)

        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as f:
            image = File(f)

            StepFactory.create(
                block=block,
                header='test header',
                text='<script src="http://example.com"></script>Some text',
                image=image
            )

        response = self.client.get(self.url)

        step = get_include(response, 'pages/blocks/steps/steps')
        self.assertEqual(
            step['attributes']['text'],
            'Some text'
        )

    def test_quotes(self):
        block = QuotesContent.objects.create_for_placeholder(self.placeholder)
        block.quotes.create(name='Ik zelf', quote="Leuk! Al zeg ik het zelf.")
        block.save()
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()['data']['relationships']['blocks']['data'][0],
            {'id': str(block.pk), 'type': 'pages/blocks/quotes'}
        )

        quotes_block = get_include(response, 'pages/blocks/quotes')
        self.assertEqual(quotes_block['relationships']['quotes']['meta']['count'], 1)

        quote = get_include(response, 'pages/blocks/quotes/quotes')

        self.assertEqual(
            quote['attributes']['name'],
            'Ik zelf'
        )
        self.assertEqual(
            quote['attributes']['quote'],
            'Leuk! Al zeg ik het zelf.'
        )

    def test_people(self):
        block = PeopleContent.objects.create_for_placeholder(self.placeholder)
        block.persons.create(name='Ik zelf', email="test@example.com", role="developer")
        block.save()
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()['data']['relationships']['blocks']['data'][0],
            {'id': str(block.pk), 'type': 'pages/blocks/people'}
        )

        quotes_block = get_include(response, 'pages/blocks/people')
        self.assertEqual(quotes_block['relationships']['persons']['meta']['count'], 1)

        quote = get_include(response, 'pages/blocks/people/persons')

        self.assertEqual(
            quote['attributes']['name'],
            'Ik zelf'
        )
        self.assertEqual(
            quote['attributes']['role'],
            'developer'
        )
        self.assertEqual(
            quote['attributes']['email'],
            'test@example.com'
        )

    def test_poll(self):
        poll = Poll()
        poll.set_current_language('en')
        poll.title = 'Favourite colour'
        poll.subtitle = 'Pick one'
        poll.save()
        block = PollContent.objects.create_for_placeholder(
            self.placeholder, poll=poll
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()['data']['relationships']['blocks']['data'][0],
            {'id': str(block.pk), 'type': 'pages/blocks/poll'}
        )

        poll_block = get_include(response, 'pages/blocks/poll')
        self.assertNotIn('title', poll_block['attributes'])
        self.assertNotIn('sub-title', poll_block['attributes'])
        self.assertEqual(
            poll_block['relationships']['poll']['data'],
            {'id': str(poll.pk), 'type': 'polls'}
        )

        included_poll = get_include(response, 'polls')
        self.assertEqual(included_poll['attributes']['title'], 'Favourite colour')
        self.assertEqual(included_poll['attributes']['subtitle'], 'Pick one')
        self.assertEqual(included_poll['attributes']['votes-cast'], 0)
        self.assertEqual(included_poll['relationships']['my-vote']['data'], None)

    def test_poll_closed_includes_results(self):
        poll = Poll()
        poll.set_current_language('en')
        poll.title = 'Favourite colour'
        poll.subtitle = 'Pick one'
        poll.status = 'closed'
        poll.show_vote_count = True
        poll.save()
        winner = PollOptionFactory.create(poll=poll, title='Blue')
        other = PollOptionFactory.create(poll=poll, title='Green')
        PollVoteFactory.create_batch(2, poll=poll, option=winner)
        PollVoteFactory.create(poll=poll, option=other)
        PollContent.objects.create_for_placeholder(
            self.placeholder, poll=poll
        )

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)

        included_poll = get_include(response, 'polls')
        self.assertEqual(included_poll['attributes']['status'], 'closed')
        self.assertEqual(included_poll['attributes']['votes-cast'], 3)

        options = {
            included['attributes']['title']: included['attributes']
            for included in response.json()['included']
            if included['type'] == 'polls/options'
        }
        self.assertEqual(options['Blue']['votes'], 2)
        self.assertTrue(options['Blue']['winner'])
        self.assertEqual(options['Green']['votes'], 1)
        self.assertFalse(options['Green']['winner'])

    def test_logos(self):
        block = LogosContent.objects.create_for_placeholder(self.placeholder)
        block.logos.create(link='http://google.com')
        block.logos.create(link='http://facebook.com')
        block.save()
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['blocks'][0]['type'], 'pages/blocks/logos')

        logos_block = get_include(response, 'pages/blocks/logos')
        self.assertEqual(logos_block['relationships']['logos']['meta']['count'], 2)

        logo = get_include(response, 'pages/blocks/logos/logos')

        self.assertEqual(
            logo['attributes']['link'],
            'http://google.com'
        )
        self.assertEqual(
            logo['attributes']['open-in-new-tab'],
            True
        )

    def test_links(self):
        block = LinksContent.objects.create_for_placeholder(self.placeholder)
        block.links.create(action_link='/iniitiatives/overview', action_text='Stay')
        block.links.create(action_link='http://facebook.com', action_text='Away', open_in_new_tab=True)
        block.save()
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['blocks'][0]['type'], 'pages/blocks/links')

        links_block = get_include(response, 'pages/blocks/links')
        self.assertEqual(links_block['relationships']['links']['meta']['count'], 2)

        link = get_include(response, 'pages/blocks/links/links')

        self.assertEqual(
            link['attributes']['action-link'],
            '/iniitiatives/overview'
        )
        self.assertEqual(
            link['attributes']['open-in-new-tab'],
            False
        )

    def test_categories(self):
        categories = CategoryFactory.create_batch(3)
        block = CategoriesContent.objects.create_for_placeholder(
            self.placeholder, language_code='en'
        )
        block.categories.set(categories)
        block.save()
        response = self.client.get(self.url, HTTP_ACCEPT_LANGUAGE='en')

        self.assertEqual(response.status_code, 200)
        block_types = [
            item['type']
            for item in response.json()['data']['relationships']['blocks']['data']
        ]
        self.assertIn('pages/blocks/categories', block_types)

        categories_block = get_include(response, 'pages/blocks/categories')
        self.assertEqual(categories_block['relationships']['categories']['meta']['count'], 3)

    def test_slides(self):
        SlidesContent.objects.create_for_placeholder(self.placeholder)

        for i in range(0, 3):
            SlideFactory(
                sequence=i,
                publication_date=now(),
                status='published',
                language='en'
            )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['blocks'][0]['type'], 'pages/blocks/slides')

        slides_block = get_include(response, 'pages/blocks/slides')
        self.assertEqual(len(slides_block['relationships']['slides']['data']), 3)

    def test_plain_text(self):
        block = PlainTextItem.objects.create_for_placeholder(self.placeholder)
        block.text = "To <b>boldly</b> go were no man has gone before!"
        block.save()
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        text_block = get_include(response, 'pages/blocks/plain-text')

        self.assertEqual(
            text_block['type'],
            'pages/blocks/plain-text'
        )

        self.assertEqual(
            text_block['attributes']['text'],
            "To <b>boldly</b> go were no man has gone before!"
        )

    def test_plain_text_link(self):
        block = PlainTextItem.objects.create_for_placeholder(self.placeholder)
        block.text = "To <a href='javascript:alert(\"Owned!\")'>link</a> to the dark side!"
        block.save()
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        text_block = get_include(response, 'pages/blocks/plain-text')

        self.assertEqual(
            text_block['type'],
            'pages/blocks/plain-text'
        )

        self.assertEqual(
            text_block['attributes']['text'],
            'To <a href="#">link</a> to the dark side!'
        )

    def test_plain_text_image(self):
        block = ImagePlainTextItem.objects.create_for_placeholder(self.placeholder)
        block.text = json.dumps({
            'html': "To <b>boldly</b> go were no man has gone before!",
            'delta': ''
        })

        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as f:
            block.image = File(f)
            block.save()
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        text_block = get_include(response, 'pages/blocks/plain-text-image')

        self.assertEqual(
            text_block['type'],
            'pages/blocks/plain-text-image'
        )

        self.assertEqual(
            text_block['attributes']['text'],
            "To <b>boldly</b> go were no man has gone before!"
        )
        self.assertIsNotNone(
            text_block['attributes']['image']['full']
        )
        self.assertEqual(
            text_block['attributes']['ratio'],
            "0.5"
        )
        self.assertEqual(
            text_block['attributes']['align'],
            "right"
        )

    def test_image(self):
        block = ImageItem.objects.create_for_placeholder(self.placeholder)
        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as f:
            block.image = File(f)
            block.save()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        text_block = get_include(response, 'pages/blocks/image')

        self.assertEqual(
            text_block['type'],
            'pages/blocks/image'
        )

        self.assertIsNotNone(
            text_block['attributes']['image']['full']
        )

    def test_closed(self):
        MemberPlatformSettings.objects.update(closed=True)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 401)

    def test_closed_user(self):
        MemberPlatformSettings.objects.update(closed=True)

        response = self.client.get(self.url, user=self.user)

        self.assertEqual(response.status_code, 200)

    def test_closed_partner(self):
        group = Group.objects.get(name='Authenticated')
        try:
            for permission in Permission.objects.filter(
                codename='api_read_{}'.format(self.model._meta.model_name)
            ):
                group.permissions.remove(
                    permission
                )
        except Permission.DoesNotExist:
            pass
        MemberPlatformSettings.objects.update(closed=True)

        response = self.client.get(self.url, user=self.user)

        self.assertEqual(response.status_code, 403)


class PageTestCase(PageAdminUrlApiTestsMixin, BluebottleTestCase):
    """
    Test the page cms endpoint.
    """
    admin_change_url_name = 'admin:pages_page_change'

    def setUp(self):
        super(PageTestCase, self).setUp()
        self.init_projects()
        self.page = PageFactory.create(language='en', slug='about', title='About us')
        self.placeholder = Placeholder.objects.create_for_object(self.page, slot='blog_contents')
        self.url = reverse('page-detail', args=(self.page.slug, ))

    def test_page_without_placeholder(self):
        """
        A page whose 'blog_contents' placeholder row was never created should
        return an empty block list instead of a 500. See BB-30127.
        """
        self.placeholder.delete()

        response = self.client.get(self.url, HTTP_ACCEPT_LANGUAGE='en')

        self.assertEqual(response.status_code, 200)

        data = response.json()['data']
        self.assertEqual(data['attributes']['title'], self.page.title)
        self.assertEqual(data['relationships']['blocks']['data'], [])

    def test_page(self):
        RawHtmlItem.objects.create_for_placeholder(self.placeholder, html='<p>Test content</p>')
        TextItem.objects.create_for_placeholder(self.placeholder, text='<p>Test content</p>')

        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as f:
            image = File(f)
            DocumentItem.objects.create_for_placeholder(
                self.placeholder,
                document=image,
                text='Some file upload'
            )

        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as f:
            image = File(f)
            PictureItem.objects.create_for_placeholder(
                self.placeholder,
                image=image,
                align='center'
            )

        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as f:
            image = File(f)
            ImageTextItem.objects.create_for_placeholder(
                self.placeholder,
                image=image,
                text='some text',
                align='center'
            )

        response = self.client.get(self.url, HTTP_ACCEPT_LANGUAGE='en')

        self.assertEqual(response.status_code, 200)

        data = response.json()['data']

        self.assertEqual(data['attributes']['title'], self.page.title)
        self.assertEqual(data['attributes']['full-page'], self.page.full_page)

        self.assertEqual(
            data['relationships']['blocks']['data'][0]['type'], 'pages/blocks/raw-html'
        )
        self.assertEqual(
            data['relationships']['blocks']['data'][1]['type'], 'pages/blocks/text'
        )
        self.assertEqual(
            data['relationships']['blocks']['data'][2]['type'], 'pages/blocks/document'
        )
        self.assertEqual(
            data['relationships']['blocks']['data'][3]['type'], 'pages/blocks/picture'
        )
        self.assertEqual(
            data['relationships']['blocks']['data'][4]['type'], 'pages/blocks/image-text'
        )

    def test_multi_language_page(self):
        # Should default to main language
        response = self.client.get(self.url, HTTP_X_APPLICATION_LANGUAGE='nl')

        data = response.json()['data']
        self.assertEqual(data['attributes']['title'], 'About us')

        # If we do have a Dutch page, it shoudl return that
        page = PageFactory.create(language='nl', slug='about', title='Over ons')
        Placeholder.objects.create_for_object(page, slot='blog_contents')
        response = self.client.get(self.url, HTTP_X_APPLICATION_LANGUAGE='nl')

        data = response.json()['data']
        self.assertEqual(data['attributes']['title'], 'Over ons')


class PlatformPageTestCase(PageAdminUrlApiTestsMixin, BluebottleTestCase):
    admin_change_url_name = 'admin:pages_platformpage_change'

    def setUp(self):
        super(PlatformPageTestCase, self).setUp()
        self.init_projects()
        PlatformPage.objects.all().delete()
        self.page = PlatformPageFactory.create(title='Start your activity')
        self.placeholder = Placeholder.objects.create_for_object(self.page, slot='blog_contents')
        self.url = reverse('platform-page-detail', args=(self.page.slug, ))

    def test_page_without_placeholder(self):
        """
        A platform page whose 'blog_contents' placeholder row was never created
        should return an empty block list instead of a 500. See BB-30127.
        """
        self.placeholder.delete()

        response = self.client.get(self.url, HTTP_ACCEPT_LANGUAGE='en')

        self.assertEqual(response.status_code, 200)

        data = response.json()['data']
        self.assertEqual(data['attributes']['title'], self.page.title)
        self.assertEqual(data['relationships']['blocks']['data'], [])

    def test_page(self):
        RawHtmlItem.objects.create_for_placeholder(self.placeholder, html='<p>Test content</p>')
        TextItem.objects.create_for_placeholder(self.placeholder, text='<p>Test content</p>')

        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as f:
            image = File(f)
            DocumentItem.objects.create_for_placeholder(
                self.placeholder,
                document=image,
                text='Some file upload'
            )

        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as f:
            image = File(f)
            PictureItem.objects.create_for_placeholder(
                self.placeholder,
                image=image,
                align='center'
            )

        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as f:
            image = File(f)
            ImageTextItem.objects.create_for_placeholder(
                self.placeholder,
                image=image,
                text='some text',
                align='center'
            )

        response = self.client.get(self.url, HTTP_ACCEPT_LANGUAGE='en')

        self.assertEqual(response.status_code, 200)

        data = response.json()['data']

        self.assertEqual(data['attributes']['title'], self.page.title)
        self.assertEqual(data['attributes']['full-page'], self.page.full_page)

        self.assertEqual(
            data['relationships']['blocks']['data'][0]['type'], 'pages/blocks/raw-html'
        )
        self.assertEqual(
            data['relationships']['blocks']['data'][1]['type'], 'pages/blocks/text'
        )
        self.assertEqual(
            data['relationships']['blocks']['data'][2]['type'], 'pages/blocks/document'
        )
        self.assertEqual(
            data['relationships']['blocks']['data'][3]['type'], 'pages/blocks/picture'
        )
        self.assertEqual(
            data['relationships']['blocks']['data'][4]['type'], 'pages/blocks/image-text'
        )

    def test_get_start_closed(self):
        settings = MemberPlatformSettings.load()
        settings.closed = True
        settings.save()
        response = self.client.get(self.url, HTTP_ACCEPT_LANGUAGE='en')
        self.assertEqual(response.status_code, 401)
        user = BlueBottleUserFactory.create()
        response = self.client.get(
            self.url, HTTP_ACCEPT_LANGUAGE='en',
            HTTP_AUTHORIZATION="JWT {0}".format(user.get_jwt_token())
        )
        self.assertEqual(response.status_code, 200)

    def test_get_privacy_closed(self):
        self.page.slug = 'privacy'
        self.page.save()
        self.url = reverse('platform-page-detail', args=(self.page.slug, ))
        settings = MemberPlatformSettings.load()
        settings.closed = True
        settings.save()
        response = self.client.get(self.url, HTTP_ACCEPT_LANGUAGE='en')
        self.assertEqual(response.status_code, 200)

    def test_get_terms_closed(self):
        self.page.slug = 'terms'
        self.page.save()
        self.url = reverse('platform-page-detail', args=(self.page.slug, ))
        settings = MemberPlatformSettings.load()
        settings.closed = True
        settings.save()
        response = self.client.get(self.url, HTTP_ACCEPT_LANGUAGE='en')
        self.assertEqual(response.status_code, 200)


class SitePlatformSettingsTestCase(BluebottleTestCase):
    """
    Integration tests for the SitePlatformSettings API.
    """

    def setUp(self):
        super(SitePlatformSettingsTestCase, self).setUp()
        self.init_projects()

    def test_site_platform_settings_header(self):
        settings = SitePlatformSettings.objects.create(
            contact_email='info@example.com',
            contact_phone='+31207158980',
            copyright='GoodUp',
            powered_by_text='Powered by',
            powered_by_link='https://goodup.com'
        )
        settings.set_current_language('en')
        settings.metadata_title = "Let's do some good!"
        settings.metadata_description = "Join our platform and start fulfilling your purpose!"
        settings.metadata_keywords = "Do-good, Awesome, Purpose"
        settings.set_current_language('nl')
        settings.metadata_title = "Doe es iets goeds!"
        settings.save()

        response = self.client.get(reverse('settings'))
        self.assertEqual(response.data['platform']['content']['contact_email'], 'info@example.com')
        self.assertEqual(response.data['platform']['content']['contact_phone'], '+31207158980')
        self.assertEqual(response.data['platform']['content']['copyright'], 'GoodUp')
        self.assertEqual(response.data['platform']['content']['powered_by_text'], 'Powered by')
        self.assertEqual(response.data['platform']['content']['powered_by_link'], 'https://goodup.com')
        self.assertEqual(response.data['platform']['content']['metadata_title'], "Let's do some good!")
        self.assertEqual(
            response.data['platform']['content']['metadata_description'],
            "Join our platform and start fulfilling your purpose!"
        )

        response = self.client.get(reverse('settings'), HTTP_X_APPLICATION_LANGUAGE='nl')
        self.assertEqual(response.data['platform']['content']['metadata_title'], "Doe es iets goeds!")
        self.assertEqual(response.data['platform']['content']['metadata_description'], None)

    def test_site_platform_settings_favicons(self):
        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as f:
            favicon = File(f)
            SitePlatformSettings.objects.create(favicon=favicon)

        response = self.client.get(reverse('settings'))

        self.assertTrue(
            response.data['platform']['content']['favicons']['large'].startswith(
                '/media/cache'
            )
        )
        self.assertTrue(
            response.data['platform']['content']['favicons']['small'].startswith(
                '/media/cache'
            )
        )

    def test_site_platform_settings_logo(self):
        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as f:
            favicon = File(f)
            SitePlatformSettings.objects.create(favicon=favicon)

        response = self.client.get(reverse('settings'))

        self.assertTrue(
            response.data['platform']['content']['favicons']['large'].startswith(
                '/media/cache'
            )
        )
        self.assertTrue(
            response.data['platform']['content']['favicons']['small'].startswith(
                '/media/cache'
            )
        )

    def test_computes_readable_text_colors_on_save(self):
        settings = SitePlatformSettings.objects.create(
            accessible_colours=True,
            action_color='#FFFF00',
            action_text_color='#FFFFFF',
            description_color='#281E50',
            description_text_color='#000000',
        )

        settings.refresh_from_db()
        self.assertEqual(settings.action_text_color.upper(), '#2A2A2A')
        self.assertEqual(settings.description_text_color.upper(), '#FFFFFF')
        self.assertGreaterEqual(
            contrast_ratio(settings.alternative_link_color, '#FFFFFF'),
            4.5,
        )
        self.assertGreaterEqual(
            contrast_ratio(settings.alternative_link_color, '#EEEEEE'),
            4.5,
        )
        self.assertEqual(settings.description_on_background_color.upper(), '#281E50')
        self.assertTrue(settings.action_on_tint_color)
        self.assertGreaterEqual(
            contrast_ratio(
                settings.action_on_tint_color,
                mix_with_white('#FFFF00', 90),
            ),
            4.5,
        )
        self.assertEqual(settings.description_on_tint_color.upper(), '#281E50')

        response = self.client.get(reverse('settings'))
        content = response.data['platform']['content']
        self.assertEqual(content['action_text_color'].upper(), '#2A2A2A')
        self.assertEqual(content['alternative_link_color'].upper(), settings.alternative_link_color.upper())
        self.assertEqual(content['action_on_tint_color'].upper(), settings.action_on_tint_color.upper())
        self.assertNotIn('action_on_tint_100_color', content)
        self.assertNotIn('action_on_tint_300_color', content)
        self.assertEqual(content['description_on_background_color'].upper(), '#281E50')
        self.assertEqual(content['description_on_tint_color'].upper(), '#281E50')
        self.assertNotIn('description_on_tint_100_color', content)
        self.assertNotIn('description_on_tint_300_color', content)

        settings.action_color = '#000000'
        settings.save()
        settings.refresh_from_db()
        self.assertEqual(settings.action_text_color.upper(), '#FFFFFF')

    def test_publishes_adjusted_fill_without_overwriting_the_chosen_colour(self):
        settings = SitePlatformSettings.objects.create(
            accessible_colours=True,
            action_color='#777777',
            description_color='#777777',
        )
        settings.refresh_from_db()

        self.assertEqual(settings.action_color.upper(), '#777777')
        self.assertEqual(settings.description_color.upper(), '#777777')
        self.assertNotEqual(settings.action_color_adjusted.upper(), '#777777')
        self.assertTrue(passes_aa('#FFFFFF', settings.action_color_adjusted))
        self.assertTrue(passes_aa('#FFFFFF', settings.description_color_adjusted))

        response = self.client.get(reverse('settings'))
        content = response.data['platform']['content']
        self.assertEqual(content['action_color'].upper(), settings.action_color_adjusted.upper())
        self.assertEqual(content['description_color'].upper(), settings.description_color_adjusted.upper())
        self.assertNotIn('action_color_adjusted', content)
        self.assertNotIn('description_color_adjusted', content)
