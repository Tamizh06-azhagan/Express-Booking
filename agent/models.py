
from django.db import models
from django.conf import settings


class AgentConversation(models.Model):

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="agent_conversation"
    )

    booking_details = models.JSONField(
        default=dict,
        blank=True
    )

    status = models.CharField(
        max_length=30,
        default="collecting_details"
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    def __str__(self):
        return f"Conversation - {self.user}"
