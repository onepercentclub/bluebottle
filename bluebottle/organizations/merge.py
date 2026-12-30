from bluebottle.organizations.models import Organization


def get_relations():
    """
    All relations pointing at an organization, except the translations
    that belong to the organization itself.
    """
    return [
        relation for relation in Organization._meta.related_objects
        if relation.get_accessor_name() != 'translations'
    ]
