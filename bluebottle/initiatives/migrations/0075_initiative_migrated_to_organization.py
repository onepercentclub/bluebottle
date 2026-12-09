from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('initiatives', '0074_merge_20260819_1215'),
    ]

    operations = [
        migrations.AddField(
            model_name='initiative',
            name='migrated_to_organization',
            field=models.BooleanField(default=False),
        ),
    ]
