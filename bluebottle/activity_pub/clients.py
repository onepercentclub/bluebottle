from io import BytesIO

import requests
from requests_http_signature import HTTPSignatureAuth, algorithms

from bluebottle.activity_pub.authentication import key_resolver
from bluebottle.activity_pub.parsers import JSONLDParser
from bluebottle.activity_pub.renderers import JSONLDRenderer
from bluebottle.activity_pub.utils import get_platform_actor, is_local

# What most ActivityPub implementations (e.g. Mastodon) send: the ActivityStreams media type,
# and the JSON-LD form the ActivityPub spec names as its equivalent as a fallback for servers
# that only negotiate on that.
CONTENT_TYPE = 'application/activity+json'
ACCEPT = 'application/activity+json, application/ld+json; profile="https://www.w3.org/ns/activitystreams"'


class JSONLDClient:
    def __init__(self):
        self.parser = JSONLDParser()
        self.renderer = JSONLDRenderer()

    def get_auth(self, actor):
        auth = HTTPSignatureAuth(
            key_id=actor.pub_url,
            key_resolver=key_resolver,
            signature_algorithm=algorithms.ED25519
        )
        return auth

    def get_headers(self, data=None):
        """
        Headers for an ActivityPub request: ask for ActivityStreams documents, and label a
        body as one. A GET has no body, so no Content-Type.
        """
        headers = {'Accept': ACCEPT}
        if data:
            headers['Content-Type'] = CONTENT_TYPE

        return headers

    def execute(self, method, url, data=None, auth=None):
        kwargs = {'headers': self.get_headers(data), 'auth': auth}
        if data:
            kwargs['data'] = data

        response = getattr(requests, method)(url, **kwargs)
        response.raise_for_status()
        stream = BytesIO(response.content)
        return (stream, response.headers.get("content-type"))

    def do_request(self, method, url, data=None, auth=None):
        if is_local(url):
            raise TypeError(f'Trying to {method} to local url: {url}')

        (stream, media_type) = self.execute(method, url, data=data, auth=auth)
        if stream and media_type:
            return self.parser.parse(stream, media_type)

    def get(self, url, auth=None):
        return self.do_request("get", url, auth=auth)

    def post(self, url, data, actor=None):
        auth = self.get_auth(actor or get_platform_actor())
        rendered_data = self.renderer.render(data)
        return self.do_request('post', url, data=rendered_data, auth=auth)

    def fetch(self, url, actor=None):
        auth = self.get_auth(actor or get_platform_actor())
        return self.get(url, auth=auth)


client = JSONLDClient()
