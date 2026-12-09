from django.db import migrations
from django.db.models import Q

SUPPORT_ENTITY_ID = 'sso-hub'


def mark_secondary_authentication_methods(apps, schema_editor):
    MemberPlatformSettings = apps.get_model('members', 'MemberPlatformSettings')
    PasswordAuthentication = apps.get_model('members', 'PasswordAuthentication')
    SAMLAuthentication = apps.get_model('members', 'SAMLAuthentication')

    SAMLAuthentication.objects.filter(entity_id=SUPPORT_ENTITY_ID).update(secondary=True)

    member_settings = MemberPlatformSettings.objects.first()
    if not member_settings or not member_settings.closed:
        return

    PasswordAuthentication.objects.filter(
        Q(email_domains__isnull=True) | Q(email_domains=[])
    ).update(secondary=True, account_creation_rules='nobody')


class Migration(migrations.Migration):

    dependencies = [
        ('members', '0130_authenticationmethod_secondary_and_more'),
    ]

    operations = [
        migrations.RunPython(mark_secondary_authentication_methods, migrations.RunPython.noop),
    ]
