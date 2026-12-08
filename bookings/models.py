from datetime import timedelta

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


def booking_expiry_time():
    return timezone.now() + timedelta(hours=8)


class Booking(models.Model):

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("accepted", "Accepted"),
        ("rejected", "Rejected"),
        ("cancelled", "Cancelled"),
        ("completed", "Completed"),
        ("expired", "Expired"),
    ]

    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="customer_bookings",
    )

    driver = models.ForeignKey(
        "drivers.Driver",
        on_delete=models.CASCADE,
        related_name="driver_bookings",
    )

    source = models.CharField(max_length=255)
    destination = models.CharField(max_length=255)

    # Customer contact number (+91XXXXXXXXXX). Optional.
    customer_phone = models.CharField(
        max_length=20,
        blank=True,
        default="",
    )

    # Exact pickup location as a Google Maps link.
    pickup_location_url = models.URLField(
        max_length=1000,
        blank=True,
        default="",
    )

    booking_date = models.DateField()
    booking_time = models.TimeField()

    distance_km = models.FloatField(
        default=0,
        validators=[MinValueValidator(0)],
    )

    fare = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0)],
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="pending",
        db_index=True,
    )

    expires_at = models.DateTimeField(
        default=booking_expiry_time,
        db_index=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            # Used by get_available_drivers() for availability checks.
            models.Index(
                fields=["driver", "booking_date", "booking_time", "status"],
                name="booking_driver_slot_idx",
            ),
        ]

    def __str__(self):
        return f"{self.customer.username} - {self.status}"


class BookingReview(models.Model):

    booking = models.OneToOneField(
        Booking,
        on_delete=models.CASCADE,
        related_name="review",
    )

    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="booking_reviews",
        editable=False,
    )

    driver = models.ForeignKey(
        "drivers.Driver",
        on_delete=models.CASCADE,
        related_name="received_reviews",
        editable=False,
    )

    rating = models.PositiveSmallIntegerField(
        validators=[
            MinValueValidator(1),
            MaxValueValidator(5),
        ]
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        # customer and driver always come from the booking,
        # so a review can never point at the wrong people.
        self.customer = self.booking.customer
        self.driver = self.booking.driver
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.driver.user.username} - {self.rating} stars"