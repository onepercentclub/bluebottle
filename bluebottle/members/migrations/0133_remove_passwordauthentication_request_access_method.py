from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('members', '0132_authenticationlog'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='passwordauthentication',
            name='request_access_method',
        ),
    ]
