"""Delivery of notifications outside the app (Web Push, SMS for urgent events).

Step 2.6 fills this in; until then notifications are in-app only.
"""

from __future__ import annotations


def schedule_delivery(notification_id: int) -> None:
    """Called after the transaction that created the notification commits."""
    return None
