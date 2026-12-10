import json
import uuid
from collections import namedtuple
from datetime import timedelta

import requests
from axes.utils import reset
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.tokens import default_token_generator
from django.core.signing import TimestampSigner, SignatureExpired, BadSignature
from django.http import Http404
from django.utils import timezone
from django.utils.http import base36_to_int
from django.utils.timezone import now
from django.utils.translation import gettext_lazy as _
from rest_framework import status, response, generics, parsers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.throttling import UserRateThrottle
from rest_framework_json_api.views import AutoPrefetchMixin
from rest_framework_jwt.views import ObtainJSONWebTokenView

from bluebottle.bb_accounts.permissions import (
    CurrentUserPermission, IsAuthenticatedOrOpenPermission,
    SignUpTokenPermission
)
from bluebottle.bb_accounts.utils import send_welcome_mail
from bluebottle.clients import properties
from bluebottle.files.views import ImageContentView
from bluebottle.initiatives.serializers import (
    MemberSerializer, CurrentMemberSerializer, AvatarImageSerializer
)
from bluebottle.members.messages import SignUpTokenMessage, PasswordResetMessage
from bluebottle.members.models import MemberPlatformSettings
from bluebottle.members.models import UserActivity
from bluebottle.members.serializers import (
    UserCreateSerializer, UserProfileSerializer,
    PasswordResetSerializer, CurrentUserSerializer,
    UserVerificationSerializer, UserDataExportSerializer, TokenLoginSerializer,
    EmailSetSerializer, PasswordUpdateSerializer, SignUpTokenSerializer,
    SignUpTokenConfirmationSerializer, UserActivitySerializer,
    CaptchaSerializer, AxesJSONWebTokenSerializer, MemberSignUpSerializer,
    PasswordStrengthSerializer, PasswordResetConfirmSerializer, AuthTokenSerializer,
    OldUserActivitySerializer, MemberProfileSerializer
)
from bluebottle.members.tokens import login_token_generator
from bluebottle.utils.permissions import IsCurrentUser
from bluebottle.utils.utils import get_client_ip
from bluebottle.utils.views import (
    RetrieveAPIView, JsonApiViewMixin, CreateAPIView, RetrieveUpdateDestroyAPIView,
    ViewPermissionsMixin
)

USER_MODEL = get_user_model()


class AxesObtainJSONWebToken(ViewPermissionsMixin, ObtainJSONWebTokenView):
    """
    API View that receives a POST with a user's username and password.

    Returns a JSON Web Token that can be used for authenticated requests.
    """
    serializer_class = AxesJSONWebTokenSerializer
    parser_classes = (parsers.JSONParser, )
    open_on_closed_platform = True


class AuthView(JsonApiViewMixin, CreateAPIView):

    open_on_closed_platform = True

    def perform_create(self, serializer):
        model = namedtuple('Model', ('pk', 'email', 'password', 'token'))

        serializer.instance = model(
            str(uuid.uuid4()),
            serializer.validated_data['user'].email,
            '**************',
            serializer.validated_data['token']
        )
        return serializer.validated_data

    serializer_class = AuthTokenSerializer


class CaptchaVerification(JsonApiViewMixin, CreateAPIView):
    open_on_closed_platform = True

    serializer_class = CaptchaSerializer

    def perform_create(self, serializer):
        ip = get_client_ip(self.request)
        reset(ip=ip)

        model = namedtuple('Model', ('pk', 'token'))

        serializer.instance = model(
            str(uuid.uuid4()),
            serializer.validated_data['token']
        )
        return serializer.validated_data


class AvatarImage(ImageContentView):
    queryset = USER_MODEL.objects
    field = 'avatar'
    allowed_sizes = AvatarImageSerializer.sizes


class UserProfileDetail(RetrieveAPIView):
    """
    Fetch User Details

    """
    queryset = USER_MODEL.objects.all()
    serializer_class = UserProfileSerializer

    permission_classes = [IsAuthenticatedOrOpenPermission]


class OldUserActivityDetail(CreateAPIView):
    """

    """
    queryset = UserActivity.objects.all()
    serializer_class = OldUserActivitySerializer
    permission_classes = [IsAuthenticated]

    def perform_create(self, serializer):
        if self.request.user.is_authenticated:
            serializer.save(user=self.request.user)


class UserActivityDetail(JsonApiViewMixin, CreateAPIView):
    queryset = UserActivity.objects.all()
    serializer_class = UserActivitySerializer
    permission_classes = [IsAuthenticated]

    def perform_create(self, serializer):
        if self.request.user.is_authenticated:
            serializer.save(user=self.request.user)


class CurrentMemberDetail(JsonApiViewMixin, AutoPrefetchMixin, RetrieveAPIView):
    """
    Retrieve details about the member
    """
    queryset = USER_MODEL.objects.all()
    serializer_class = CurrentMemberSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self, *args, **kwargs):
        return self.request.user


class MemberProfileDetail(JsonApiViewMixin, AutoPrefetchMixin, RetrieveUpdateDestroyAPIView):
    """
    Retrieve details about the member
    """
    queryset = USER_MODEL.objects.all()
    serializer_class = MemberProfileSerializer
    permission_classes = [IsCurrentUser]

    def perform_destroy(self, instance):
        instance.anonymize()


class MemberDetail(JsonApiViewMixin, AutoPrefetchMixin, RetrieveAPIView):
    """
    Retrieve details about the member
    """
    queryset = USER_MODEL.objects.all()
    serializer_class = MemberSerializer

    permission_classes = [IsAuthenticatedOrOpenPermission]


class MemberSignUp(JsonApiViewMixin, AutoPrefetchMixin, CreateAPIView):
    """
    Retrieve details about the member
    """
    open_on_closed_platform = True

    queryset = USER_MODEL.objects.all()
    serializer_class = MemberSignUpSerializer

    permission_classes = []

    def perform_create(self, serializer):
        serializer.validated_data['is_active'] = True
        super().perform_create(serializer)


class PasswordStrengthDetail(ViewPermissionsMixin, JsonApiViewMixin, generics.CreateAPIView):
    permission_classes = []
    open_on_closed_platform = True

    serializer_class = PasswordStrengthSerializer

    def perform_create(self, serializer, *args, **kwargs):
        serializer.is_valid(raise_exception=True)

        model = namedtuple('Model', 'pk')
        serializer.instance = model(str(uuid.uuid4()))


class CurrentUser(RetrieveAPIView):
    """
    Fetch Current User

    """
    queryset = USER_MODEL.objects.all()
    serializer_class = CurrentUserSerializer

    permission_classes = (CurrentUserPermission, )

    def get_object(self):
        if isinstance(self.request.user, AnonymousUser):
            raise Http404()
        return self.request.user


class Logout(ViewPermissionsMixin, generics.CreateAPIView):
    """
    Log the user out

    """
    permission_classes = (IsAuthenticated, )

    def create(self, request, *args, **kwargs):
        if self.request.user.is_authenticated:
            self.request.user.last_logout = timezone.now()
            self.request.user.save()

        return response.Response('Logged out', status=status.HTTP_201_CREATED)


class SignUpToken(JsonApiViewMixin, CreateAPIView):
    """
    Request a signup token

    """
    open_on_closed_platform = True

    permission_classes = [SignUpTokenPermission]

    queryset = USER_MODEL.objects.all()
    serializer_class = SignUpTokenSerializer

    def perform_create(self, serializer):
        instance = serializer.save()
        token = TimestampSigner().sign(instance.pk)
        if instance.accepted:
            SignUpTokenMessage(
                instance,
                custom_message={
                    'token': token,
                    'url': serializer.validated_data.get('url', ''),
                    'segment_id': serializer.validated_data.get('segment_id', '')
                },
            ).compose_and_send()
        return instance


class SignUpTokenConfirmation(JsonApiViewMixin, CreateAPIView):
    """
    Confirm a signup token

    """
    open_on_closed_platform = True

    queryset = USER_MODEL.objects.all()
    serializer_class = SignUpTokenConfirmationSerializer
    permission_classes = []

    def perform_create(self, serializer):

        try:
            signer = TimestampSigner()
            member = self.queryset.get(
                pk=signer.unsign(serializer.validated_data['token'], max_age=timedelta(hours=24))
            )

            if member.is_active:
                raise ValidationError({'token': _('The link to activate your account has already been used.')})

        except SignatureExpired:
            raise ValidationError({'token': _('The link to activate your account has expired. Please sign up again.')})
        except BadSignature:
            raise ValidationError({'token': _('Something went wrong on our side. Please sign up again.')})

        serializer.instance = member
        serializer.save(is_active=True)
        send_welcome_mail(serializer.instance)


class UserCreate(ViewPermissionsMixin, generics.CreateAPIView):
    """
    Create User

    """
    permission_classes = []
    # Signup on closed platforms is refused in perform_create
    open_on_closed_platform = True

    queryset = USER_MODEL.objects.all()
    serializer_class = UserCreateSerializer

    def get_name(self):
        return "Users"

    def perform_create(self, serializer):
        settings = MemberPlatformSettings.load()
        if settings.closed:
            raise PermissionDenied()
        if 'primary_language' not in serializer.validated_data:
            serializer.save(primary_language=properties.LANGUAGE_CODE, is_active=True)
        else:
            serializer.save(is_active=True)


class PasswordResetConfirm(JsonApiViewMixin, CreateAPIView):
    """
    Allows a new password to be set in the resource that is a valid password
    reset hash.
    """

    open_on_closed_platform = True

    serializer_class = PasswordResetConfirmSerializer

    def perform_create(self, serializer):
        # The uidb36 and the token are checked by the URLconf.
        try:
            uidb36, token = serializer.validated_data['token'].split('-', 1)
        except ValueError:
            raise ValidationError('Invalid token')

        try:
            user = USER_MODEL.objects.get(pk=base36_to_int(uidb36))
        except (ValueError, OverflowError, USER_MODEL.DoesNotExist):
            raise ValidationError('Token expired')

        if default_token_generator.check_token(user, token):

            user.set_password(serializer.validated_data['password'])
            user.save()

            # return a jwt token so the user can be logged in immediately
            serializer.validated_data['jwt_token'] = user.get_jwt_token()

            model = namedtuple('Model', ('pk', 'password', 'jwt_token', 'token'))
            serializer.instance = model(
                str(uuid.uuid4()),
                '*******',
                serializer.validated_data['jwt_token'],
                serializer.validated_data['token'],
            )
        else:
            raise ValidationError('Token expired')

    def get(self, *args, **kwargs):
        user = self._get_user(self.kwargs.get('uidb36'))
        token = self.kwargs.get('token')

        if user is not None and default_token_generator.check_token(user,
                                                                    token):
            return response.Response(status=status.HTTP_200_OK)
        return response.Response({'message': 'Token expired'},
                                 status=status.HTTP_400_BAD_REQUEST)


class PasswordReset(JsonApiViewMixin, CreateAPIView):
    """
    Allows a password reset to be initiated for valid users in the system. An
    email will be sent to the user with a
    password reset link upon successful submission.
    """
    open_on_closed_platform = True

    serializer_class = PasswordResetSerializer
    throttle_classes = [UserRateThrottle]

    def perform_create(self, serializer):
        users = list(
            USER_MODEL.objects.filter(
                email__iexact=serializer.validated_data['email'], is_active=True
            ).order_by('-pk')
        )
        if users:
            user = next((u for u in users if u.has_usable_password()), users[0])
            PasswordResetMessage(user).compose_and_send()

        model = namedtuple('Model', ('pk', 'email'))
        serializer.instance = model(str(uuid.uuid4()), serializer.validated_data['email'])


class PasswordProtectedMemberCreateApiView(JsonApiViewMixin, CreateAPIView):
    permission_classes = (IsAuthenticated, )
    queryset = USER_MODEL.objects.all()

    def perform_create(self, serializer):
        user = self.request.user

        serializer.instance = user
        user.last_logout = now()

        super().perform_create(serializer)


class EmailSetView(PasswordProtectedMemberCreateApiView):
    serializer_class = EmailSetSerializer


class PasswordSetView(PasswordProtectedMemberCreateApiView):
    serializer_class = PasswordUpdateSerializer


class TokenLogin(ViewPermissionsMixin, generics.CreateAPIView):

    permission_classes = []
    open_on_closed_platform = True

    serializer_class = TokenLoginSerializer

    def post(self, request, *args, **kwargs):
        serializer = self.serializer_class(data=request.data)

        serializer.is_valid(raise_exception=True)
        user_id = serializer.validated_data['user_id']
        token = serializer.validated_data['token']

        try:
            user = USER_MODEL.objects.get(pk=user_id)

        except USER_MODEL.DoesNotExist:
            return response.Response(status=status.HTTP_404_NOT_FOUND)

        if login_token_generator.check_token(user, token):
            user.last_login = now()
            user.save()

            return response.Response(
                {'token': user.get_jwt_token()},
                status=status.HTTP_201_CREATED
            )

        return response.Response(status=status.HTTP_404_NOT_FOUND)


class UserVerification(ViewPermissionsMixin, generics.CreateAPIView):
    permission_classes = (IsAuthenticated,)
    queryset = USER_MODEL.objects.all()
    serializer_class = UserVerificationSerializer

    def perform_create(self, serializer):
        verification_response = requests.post(
            'https://www.google.com/recaptcha/api/siteverify',
            data={
                'secret': properties.RECAPTCHA_SECRET,
                'response': serializer.validated_data['token']
            }
        )
        data = json.loads(verification_response.content)

        if data.get('success'):
            self.request.user.verified = True
            self.request.user.save()
        else:
            raise PermissionDenied('Could not verify token')


class UserDataExport(RetrieveAPIView):
    queryset = USER_MODEL.objects.all()
    serializer_class = UserDataExportSerializer

    permission_classes = (CurrentUserPermission, )

    def get_object(self):
        if isinstance(self.request.user, AnonymousUser):
            raise Http404()

        return self.request.user
