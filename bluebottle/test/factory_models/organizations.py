from builtins import object

import factory

from bluebottle.organizations.models import (
    OrganizationContact, Organization, OrganizationMember
)
from .accounts import BlueBottleUserFactory


class OrganizationFactory(factory.DjangoModelFactory):
    class Meta(object):
        model = Organization

    name = factory.Sequence(lambda n: 'Organization_{0}'.format(n))
    slug = factory.Sequence(lambda n: 'organization_{0}'.format(n))
    website = 'https://goodup.com'
    owner = factory.SubFactory(BlueBottleUserFactory)

    @factory.post_generation
    def created(obj, create, extracted, **kwargs):
        """
        Pass `created=<datetime>` to override the creation date. `created` uses
        auto_now_add, so it is set after the instance is created and saved again.
        """
        if extracted:
            obj.created = extracted
            if create:
                obj.save(update_fields=['created'])


class OrganizationMemberFactory(factory.DjangoModelFactory):
    class Meta(object):
        model = OrganizationMember

    member = factory.SubFactory(BlueBottleUserFactory)
    organization = factory.SubFactory(OrganizationFactory)


class OrganizationContactFactory(factory.DjangoModelFactory):
    class Meta(object):
        model = OrganizationContact

    name = factory.Sequence(lambda n: 'Contact_{0}'.format(n))
    phone = factory.Sequence(lambda n: '555-{0}'.format(n))
    email = factory.Sequence(lambda n: '{0}@example.com'.format(n))
    owner = factory.SubFactory(BlueBottleUserFactory)
