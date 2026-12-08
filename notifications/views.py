
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework_simplejwt.authentication import JWTAuthentication

from .models import Notification


class CustomerNotificationsAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):

        if request.user.role != "customer":
            return Response(
                {"error": "Only customers can view notifications"},
                status=status.HTTP_403_FORBIDDEN
            )

        notifications = Notification.objects.filter(
            user=request.user
        ).select_related("booking").order_by("-created_at")

        notification_list = []

        for notification in notifications:

            notification_list.append({
                "id": notification.id,
                "booking_id": notification.booking_id,
                "type": notification.notification_type,
                "title": notification.title,
                "message": notification.message,
                "is_read": notification.is_read,
                "created_at": notification.created_at.isoformat()
            })

        unread_count = notifications.filter(is_read=False).count()

        return Response({
            "total_notifications": len(notification_list),
            "unread_count": unread_count,
            "notifications": notification_list
        })


class MarkNotificationReadAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def patch(self, request, notification_id):

        if request.user.role != "customer":
            return Response(
                {"error": "Only customers can update notifications"},
                status=status.HTTP_403_FORBIDDEN
            )

        try:
            notification = Notification.objects.get(
                id=notification_id,
                user=request.user
            )
        except Notification.DoesNotExist:
            return Response(
                {"error": "Notification not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        notification.is_read = True
        notification.save(update_fields=["is_read"])

        return Response({
            "message": "Notification marked as read",
            "notification_id": notification.id,
            "is_read": notification.is_read
        })
