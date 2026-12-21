import json
import re
from itertools import count
from urllib.parse import parse_qs, urlparse

import httmock
import inflection
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from django.db import connection
from django.test import Client as TestClient
from requests import Request, Response
from requests_http_signature import HTTPSignatureAuth, algorithms

from bluebottle.clients.utils import LocalTenant

JSON_LD_CONTEXT = [
    'https://www.w3.org/ns/activitystreams',
    'https://w3id.org/security/v1',
    'https://goodup.com/json-ld',
]

ACTIVITY_PUB_MEDIA_TYPES = ('application/ld+json', 'application/activity+json')


class MockObjectStore:
    """
    The objects a mock server published, by IRI.

    Objects are published without an id: the store gives them an IRI under
    `base_url`, based on their type (e.g. <base_url>/activity-pub/impact-measurement/1).
    """

    def __init__(self, base_url):
        self.base_url = base_url
        self.objects = {}
        self._ids = count(1)

    def __contains__(self, iri):
        return iri in self.objects

    def get(self, iri):
        return self.objects[iri]

    def new_iri(self, type):
        path = inflection.dasherize(inflection.underscore(type))
        return f'{self.base_url}/activity-pub/{path}/{next(self._ids)}'

    def publish(self, object):
        """
        Store an object, and the objects embedded in it. Objects without an id
        get one; the id is set on the object itself, so the caller sees it.
        """
        if 'id' not in object:
            object['id'] = self.new_iri(object['type'])

        self.objects[object['id']] = object

        for value in object.values():
            for embedded in (value if isinstance(value, list) else [value]):
                if isinstance(embedded, dict) and 'type' in embedded:
                    self.publish(embedded)

        return object


class MockActivityPubClient:
    """
    The client side of the mock server: the only part that talks to Bluebottle.

    Requests are signed as `key_id` and sent in-process through the Django test
    client. The tenant middleware picks the platform from the Host header, which
    is taken from the url.
    """

    def __init__(self, key_id, private_key_pem):
        self.auth = HTTPSignatureAuth(
            signature_algorithm=algorithms.ED25519,
            key=private_key_pem.encode(),
            key_id=key_id,
        )
        self.client = TestClient()
        self.responses = []

    def deliver(self, actor_iri, activity, media_type='application/ld+json'):
        """
        Post an activity to the inbox of an actor on the Bluebottle platform.
        """
        actor = self.request('get', actor_iri, media_type=media_type)
        return self.request('post', actor['inbox'], activity, media_type=media_type)

    def request(self, method, url, data=None, media_type='application/ld+json'):
        """
        `media_type` is sent as Accept, and as Content-Type of a body.
        """
        body = json.dumps(data).encode() if data is not None else b''
        request = Request(
            method.upper(), url, data=body or None, headers={'Content-Type': media_type}
        ).prepare()
        signed = self.auth(request)

        parsed = urlparse(url)

        # The tenant middleware switches the (shared) database connection to the
        # tenant of the request and leaves it there: switch back to the caller's
        # tenant afterwards.
        with LocalTenant(connection.tenant):
            response = self.client.generic(
                method.upper(),
                url,
                data=body,
                content_type=media_type,
                secure=parsed.scheme == 'https',
                headers=dict(signed.headers, Accept=media_type),
                SERVER_NAME=parsed.hostname,
                HTTP_HOST=parsed.netloc,
            )

        if response.status_code not in (200, 201, 202, 204):
            raise Exception(
                f'Bluebottle refused {method.upper()} {url}: {response.status_code} {response.content}'
            )

        self.responses.append(response)

        return json.loads(response.content) if response.content else None


class MockActivityPubServer:
    def __init__(self):
        self.domain = 'mock.example.com'
        self.base_url = f'https://{self.domain}'
        self.store = MockObjectStore(self.base_url)

        private_key = ed25519.Ed25519PrivateKey.generate()
        private_key_pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption()
        ).decode('utf-8')
        public_key_pem = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo
        ).decode('utf-8')

        self.organization_iri = self.store.new_iri('Organization')
        self.store.publish({
            'id': self.organization_iri,
            'type': 'Organization',
            'name': 'Mock organization',
            'preferredUsername': 'mock-organization',
            'summary': 'An organization on a mock server',
            'url': f'{self.base_url}/en/organizations/mock-organization',
            'inbox': self.store.new_iri('inbox'),
            'outbox': self.store.new_iri('outbox'),
            'publicKey': {
                'id': self.store.new_iri('public-key'),
                'owner': self.organization_iri,
                'publicKeyPem': public_key_pem,
            },
        })

        self.client = MockActivityPubClient(self.organization_iri, private_key_pem)

        self.requests = []
        self.inbox = []
        self._mock = httmock.HTTMock(self._handle)

    @property
    def organization(self):
        return self.store.get(self.organization_iri)

    @property
    def webfinger_uri(self):
        return f'acct:{self.organization["preferredUsername"]}@{self.domain}'

    def start(self):
        self._mock.__enter__()

    def stop(self):
        self._mock.__exit__(None, None, None)

    def _handle(self, url, request):
        if url.netloc != self.domain:
            # Not for us: let httmock fall through to other handlers / the network
            return None

        self.requests.append(request)
        iri = f'{self.base_url}{url.path}'

        if url.path == '/.well-known/webfinger' and request.method == 'GET':
            return self.webfinger(parse_qs(url.query).get('resource', [None])[0])

        if iri in self.store and request.method == 'GET':
            return self._response(
                200,
                dict({'@context': JSON_LD_CONTEXT}, **self.store.get(iri)),
                content_type='application/ld+json'
            )

        if iri == self.organization['inbox']:
            if request.method != 'POST':
                return self._response(405, {'detail': 'Method not allowed.'})
            return self.receive(request)

        return self._response(404, {'detail': 'Not found.'})

    def webfinger(self, resource):
        if resource is None:
            return self._response(400, {'detail': 'Missing resource.'})

        # The organization's page (or a page below it) resolves to the organization
        if re.match(rf'{re.escape(self.organization["url"])}(/.*)?$', resource):
            return self._response(200, {
                'subject': self.webfinger_uri,
                'aliases': [self.organization_iri],
                'links': [{
                    'rel': 'self',
                    'type': 'application/activity+json',
                    'href': self.organization_iri,
                }]
            }, content_type='application/jrd+json')

        return self._response(404, {'detail': 'Not found.'})

    def receive(self, request):
        content_type = request.headers.get('content-type', '').split(';')[0].strip()
        if content_type not in ACTIVITY_PUB_MEDIA_TYPES:
            return self._response(415, {'detail': f'Unsupported media type: {content_type}'})

        if 'signature' not in request.headers:
            return self._response(401, {'detail': 'Missing signature.'})

        try:
            body = request.body.decode() if isinstance(request.body, bytes) else request.body
            activity = json.loads(body)
        except (TypeError, ValueError):
            return self._response(400, {'detail': 'Invalid JSON.'})

        if activity.get('type') != 'Follow':
            return self._response(400, {'detail': f'Unsupported activity: {activity.get("type")}'})

        if not activity.get('actor'):
            return self._response(400, {'detail': 'Missing actor.'})

        if activity.get('object') != self.organization_iri:
            return self._response(400, {'detail': 'Can only follow the organization.'})

        self.inbox.append(activity)

        # Like Bluebottle's inbox: accepted, handled asynchronously, no body
        return self._response(202)

    def accept(self, follow, media_type='application/ld+json'):
        """
        Accept a Follow received in the inbox, by sending an Accept to the
        follower on the Bluebottle platform.
        """
        return self.deliver(follow['actor'], {
            'type': 'Accept',
            'actor': self.organization_iri,
            'object': follow['id'],
        }, media_type=media_type)

    def create(self, follow, object):
        """
        Send a Create for `object` to the follower of a (accepted) Follow.
        """
        return self.deliver(follow['actor'], {
            'type': 'Create',
            'actor': self.organization_iri,
            'object': object,
        })

    def impact_measurement(self, name, published, valuations):
        """
        Build an ImpactMeasurement. `valuations` is a list of
        (IRI of what is valued, e.g. an SDG, amount, ISO 4217 currency) tuples.
        """
        return self.store.publish({
            'type': 'ImpactMeasurement',
            'name': name,
            'published': published,
            'attributedTo': self.organization_iri,
            'items': [
                {
                    'type': 'Valuation',
                    'about': about,
                    'value': value,
                    'currency': currency,
                }
                for (about, value, currency) in valuations
            ],
        })

    def deliver(self, actor_iri, activity, media_type='application/ld+json'):
        """
        Publish an activity and have the client post it to the inbox of an actor
        on the Bluebottle platform.
        """
        self.store.publish(activity)
        activity = dict({'@context': JSON_LD_CONTEXT}, **activity)

        self.client.deliver(actor_iri, activity, media_type=media_type)

        return activity

    def _response(self, status_code, data=None, content_type='application/json'):
        if data is None:
            response = Response()
            response.status_code = status_code
            response._content = b''
            return response

        return httmock.response(
            status_code, json.dumps(data), {'content-type': content_type}
        )
