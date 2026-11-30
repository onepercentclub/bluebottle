import os

import django.db.models.deletion
from django.db import migrations

import bluebottle.files.fields


FIELDS = (
    ('logo', 'new_logo'),
    ('image', 'new_image'),
)


def move_to_image_models(apps, schema_editor):
    Organization = apps.get_model('organizations', 'Organization')
    Image = apps.get_model('files', 'Image')

    for organization in Organization.objects.all().iterator():
        changed = False
        for old_field, new_field in FIELDS:
            name = getattr(organization, old_field).name
            if not name:
                continue

            image = Image.objects.create(
                file=name,
                name=os.path.basename(name)[:500],
                owner_id=organization.owner_id,
                used=True,
            )
            setattr(organization, new_field, image)
            changed = True

        if changed:
            organization.save()


def move_to_image_fields(apps, schema_editor):
    Organization = apps.get_model('organizations', 'Organization')

    for organization in Organization.objects.all().iterator():
        changed = False
        for old_field, new_field in FIELDS:
            image = getattr(organization, new_field)
            if image and image.file:
                setattr(organization, old_field, image.file.name)
                changed = True

        if changed:
            organization.save(update_fields=[old_field for old_field, _ in FIELDS])


class Migration(migrations.Migration):

    dependencies = [
        ('files', '0016_alter_document_owner_alter_image_owner_and_more'),
        ('organizations', '0027_organization_color'),
    ]

    operations = [
        migrations.AddField(
            model_name='organization',
            name='new_logo',
            field=bluebottle.files.fields.ImageField(
                blank=True,
                help_text='Organization logo',
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='organization_logo_set',
                to='files.image',
                verbose_name='Logo',
            ),
        ),
        migrations.AddField(
            model_name='organization',
            name='new_image',
            field=bluebottle.files.fields.ImageField(
                blank=True,
                help_text='Organization image',
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='organization_image_set',
                to='files.image',
                verbose_name='Main image',
            ),
        ),
        migrations.RunPython(move_to_image_models, move_to_image_fields),
    ]
