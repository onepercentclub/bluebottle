from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('funding', '0087_alter_legacypayment_options_and_more'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='fundingplatformsettings',
            name='public_accounts',
        ),
    ]
