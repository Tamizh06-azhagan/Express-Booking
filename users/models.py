
from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):

    ROLE_CHOICES = [
        ('customer', 'Customer'),
        ('driver', 'Driver'),
    ]

    google_sub = models.CharField(
        max_length=255,
        unique=True,
        null=True,
        blank=True
    )

    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES,
        default='customer'
    )

    phone = models.CharField(max_length=15, blank=True)
