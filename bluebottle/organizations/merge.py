from bluebottle.organizations.models import Organization
from bluebottle.activity_pub.models import Move, ActivityPubModel

COPY_FIELDS = ('website', 'logo', 'image', 'color')


def has_actor(organization):
    return hasattr(organization, 'activity_pub_organization')


def is_used(organization, ignore_origin=False):
    if organization.origin_id and not ignore_origin:
        return True
    for relation in get_relations():
        if relation.related_model._base_manager.filter(
            **{relation.field.name: organization}
        ).exists():
            return True
    return False


def get_relations():
    """
    All relations pointing at an organization, except the translations
    that belong to the organization itself.
    """
    return [
        relation for relation in Organization._meta.related_objects
        if relation.get_accessor_name() != 'translations'
    ]


def merge_organizations(sources, target):
    """
    Move everything that points at the source organizations to the target,
    fill in what the target is missing and delete the sources.

    Organizations that are the organization of a GoodUp Connect actor can not be
    a source, since an organization can only have one actor.

    Returns the sources that could not be deleted because they are still in use.
    """
    for relation in get_relations():
        if relation.one_to_one:
            continue

        relation.related_model._base_manager.filter(
            **{
                '{}__in'.format(relation.field.name): sources
            }
        ).update(**{relation.field.name: target})

    # Always saved, so the search index gets updated for everything that moved
    changed = ['updated']

    for field in COPY_FIELDS:
        if not getattr(target, field):
            for source in sources:
                if getattr(source, field):
                    setattr(target, field, getattr(source, field))
                    changed.append(field)
                    break

    if not target.verified and any(source.verified for source in sources):
        target.verified = True
        changed.append('verified')

    target.save(update_fields=changed)

    for source in sources:
        if hasattr(source, 'activity_pub_model'):
            iri = source.activity_pub_model.pub_url
            source.activity_pub_model.delete(also_known_as=target.activity_pub_model)
            tombstone = ActivityPubModel.objects.from_iri(iri)

            Move.objects.create(object=tombstone, target=target.activity_pub_model)

        source.delete()
