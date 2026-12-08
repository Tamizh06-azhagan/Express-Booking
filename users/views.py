
from django.shortcuts import render
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests

from django.conf import settings
from django.contrib.auth import get_user_model

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework_simplejwt.tokens import RefreshToken

from .serializers import GoogleLoginSerializer

User = get_user_model()


class GoogleLoginView(APIView):

    authentication_classes = []
    permission_classes = []

    def post(self, request):

        serializer = GoogleLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        credential = serializer.validated_data['credential']

        try:
            google_user = id_token.verify_oauth2_token(
                credential,
                google_requests.Request(),
                settings.GOOGLE_CLIENT_ID
            )

            google_sub = google_user['sub']
            email = google_user.get('email')

            if not email or not google_user.get('email_verified'):
                return Response(
                    {"error": "Verified Google email is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            role = request.query_params.get('role')

            if role not in ['customer', 'driver']:
                return Response(
                    {"error": "Invalid account type"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            user = User.objects.filter(
                google_sub=google_sub
            ).first()

            if user is None:

                if User.objects.filter(email__iexact=email).exists():
                    return Response(
                        {"error": "This email already has an account. Contact support."},
                        status=status.HTTP_409_CONFLICT
                    )

                user = User.objects.create_user(
                    username=f"google_{google_sub}",
                    email=email,
                    google_sub=google_sub,
                    role=role
                )

            elif user.role != role:
                return Response(
                    {"error": "This Google account is registered under another role."},
                    status=status.HTTP_403_FORBIDDEN
                )

            # Check whether driver profile is already completed

            driver_profile_completed = False

            if user.role == 'driver':

                from drivers.models import Driver

                driver_profile_completed = Driver.objects.filter(
                    user=user
                ).exists()

            # Generate JWT tokens

            refresh = RefreshToken.for_user(user)

            return Response({
                "message": "Google login successful",
                "role": user.role,
                "driver_profile_completed": driver_profile_completed,
                "access": str(refresh.access_token),
                "refresh": str(refresh)
            })

        except ValueError as e:
             print("GOOGLE TOKEN ERROR:", repr(e))

        return Response(
        {"error": "Invalid Google token"},
        status=status.HTTP_401_UNAUTHORIZED
    )


def login_page(request):
    return render(request, 'login.html', {
        'google_client_id': settings.GOOGLE_CLIENT_ID
    })


def customer_dashboard(request):
    return render(request, 'customer_dashboard.html')
