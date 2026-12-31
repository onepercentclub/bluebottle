from django.db import migrations


class Migration(migrations.Migration):
    # Kept separate from 0028: Postgres refuses to alter the foreign key
    # constraints in the same transaction that filled them with data.

    dependencies = [
        ('organizations', '0028_migrate_logo_and_image_to_files'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='organization',
            name='logo',
        ),
        migrations.RemoveField(
            model_name='organization',
            name='image',
        ),
        migrations.RenameField(
            model_name='organization',
            old_name='new_logo',
            new_name='logo',
        ),
        migrations.RenameField(
            model_name='organization',
            old_name='new_image',
            new_name='image',
        ),
    ]
